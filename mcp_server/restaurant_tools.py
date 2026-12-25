from typing import Annotated, Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from mcp.server.mcpserver.exceptions import ToolError

from backend.app.database import SessionLocal
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.schemas.restaurant import (
    DishMenuItem,
    MCPRestaurantSearchItem,
    MCPRestaurantSearchResponse,
    RestaurantMenuResponse,
    RestaurantSearchDiagnosticsResponse,
    RestaurantSearchFilterCountsResponse,
)
from backend.app.services.restaurant_catalog import (
    RestaurantSearchFilterCounts,
    eligible_dishes,
    search_restaurants,
)
from mcp_server.auth import get_authenticated_user_id


def _get_active_user(db) -> User:
    user = db.scalar(
        select(User).where(
            User.id == get_authenticated_user_id(),
            User.is_active.is_(True),
        )
    )
    if user is None:
        raise ToolError("Authenticated user profile was not found or is inactive.")
    return user


def register_restaurant_tools(server) -> None:
    @server.tool(
        name="search_restaurants",
        description=(
            "Search restaurants using catalog filters and the authenticated user's dietary and allergen restrictions. "
            "The cuisine argument is for cuisine categories such as South Indian, North Indian, Chinese, or Biryani; "
            "dietary labels such as vegetarian, veg, non-veg, eggetarian, and Jain are treated as stricter dish filters "
            "in addition to the authenticated user's saved restrictions. Each result includes open_hours as the "
            "scheduled daily local-time range and is_open as the current status evaluated in Asia/Kolkata. "
            "Use availability='any' when the user does not specify whether restaurants should be open or closed, "
            "availability='open' for open restaurants only, and availability='closed' for closed restaurants only."
        ),
        structured_output=True,
    )
    def search_restaurants_tool(
        city: str | None = None,
        cuisine: str | None = None,
        min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
        max_price: Annotated[int | None, Field(gt=0)] = None,
        open_now: bool = False,
        availability: Literal["any", "open", "closed"] = "any",
        page: Annotated[int, Field(ge=1)] = 1,
        page_size: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> MCPRestaurantSearchResponse:
        db = SessionLocal()
        try:
            user = _get_active_user(db)
            restaurants = db.scalars(
                select(Restaurant)
                .order_by(Restaurant.id)
                .options(selectinload(Restaurant.dishes))
            ).all()
            filter_counts: RestaurantSearchFilterCounts | None = None

            def remember_filter_counts(value: RestaurantSearchFilterCounts) -> None:
                nonlocal filter_counts
                filter_counts = value

            matches = search_restaurants(
                restaurants,
                user,
                city=city,
                cuisine=cuisine,
                min_rating=min_rating,
                max_price=max_price,
                open_now=open_now,
                availability=availability,
                on_diagnostics=remember_filter_counts,
            )
            start = (page - 1) * page_size
            results = [
                MCPRestaurantSearchItem(
                    id=match.restaurant.id,
                    name=match.restaurant.name,
                    city=match.restaurant.city,
                    cuisine=match.restaurant.cuisine,
                    rating=match.restaurant.rating,
                    is_open=match.is_open_now,
                    eligible_dish_count=len(match.eligible_dishes),
                    lowest_eligible_dish_price=min(dish.price for dish in match.eligible_dishes),
                    open_hours=match.restaurant.open_hours,
                )
                for match in matches[start : start + page_size]
            ]
            return MCPRestaurantSearchResponse(
                results=results,
                page=page,
                page_size=page_size,
                total=len(matches),
                diagnostics=RestaurantSearchDiagnosticsResponse(
                    city=city,
                    availability=availability,
                    cuisine=cuisine,
                    min_rating=min_rating,
                    max_price=max_price,
                    open_now=open_now,
                    page=page,
                    page_size=page_size,
                    user_diet=user.diet,
                    user_allergen_count=len(user.allergens or []),
                    filter_counts=RestaurantSearchFilterCountsResponse(
                        **filter_counts.__dict__
                    ),
                ),
            )
        finally:
            db.close()

    @server.tool(
        name="get_menu",
        description="Get the eligible menu for a restaurant using the authenticated user's dietary and allergen restrictions.",
        structured_output=True,
    )
    def get_menu(
        restaurant_id: Annotated[str, Field(min_length=1, max_length=10)],
    ) -> RestaurantMenuResponse:
        db = SessionLocal()
        try:
            user = _get_active_user(db)
            restaurant = db.scalar(
                select(Restaurant)
                .where(Restaurant.id == restaurant_id)
                .options(selectinload(Restaurant.dishes))
            )
            if restaurant is None:
                raise ToolError("Restaurant not found.")

            dishes = eligible_dishes(user, restaurant.dishes)
            return RestaurantMenuResponse(
                restaurant_id=restaurant.id,
                restaurant_name=restaurant.name,
                city=restaurant.city,
                cuisine=restaurant.cuisine,
                dishes=[
                    DishMenuItem(
                        id=dish.id,
                        name=dish.name,
                        veg_type=dish.veg_type,
                        jain_friendly=dish.jain_friendly,
                        spice_level=dish.spice_level,
                        allergens=dish.allergens,
                        price=dish.price,
                        prep_minutes=dish.prep_minutes,
                        rating=dish.rating,
                    )
                    for dish in dishes
                ],
            )
        finally:
            db.close()
