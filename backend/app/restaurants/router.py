from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.auth.dependencies import get_current_user
from backend.app.database import get_db
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.schemas.restaurant import (
    DishMenuItem,
    RestaurantMenuResponse,
    RestaurantSearchItem,
    RestaurantSearchResponse,
)
from backend.app.services.restaurant_catalog import eligible_dishes, search_restaurants


router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get("", response_model=RestaurantSearchResponse)
def get_restaurants(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    city: str | None = None,
    cuisine: str | None = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    max_price: Annotated[int | None, Query(gt=0)] = None,
    open_now: bool = False,
    availability: Literal["any", "open", "closed"] = "any",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RestaurantSearchResponse:
    statement = (
        select(Restaurant)
        .order_by(Restaurant.id)
        .options(selectinload(Restaurant.dishes))
    )
    restaurants = db.scalars(statement).all()
    matches = search_restaurants(
        restaurants,
        current_user,
        city=city,
        cuisine=cuisine,
        min_rating=min_rating,
        max_price=max_price,
        open_now=open_now,
        availability=availability,
    )
    total = len(matches)
    start = (page - 1) * page_size
    results = [
        RestaurantSearchItem(
            id=match.restaurant.id,
            name=match.restaurant.name,
            city=match.restaurant.city,
            cuisine=match.restaurant.cuisine,
            rating=match.restaurant.rating,
            is_open=match.is_open_now,
            eligible_dish_count=len(match.eligible_dishes),
            lowest_eligible_dish_price=min(dish.price for dish in match.eligible_dishes),
        )
        for match in matches[start : start + page_size]
    ]
    return RestaurantSearchResponse(results=results, page=page, page_size=page_size, total=total)


@router.get("/{restaurant_id}/menu", response_model=RestaurantMenuResponse)
def get_restaurant_menu(
    restaurant_id: str,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RestaurantMenuResponse:
    statement = (
        select(Restaurant)
        .where(Restaurant.id == restaurant_id)
        .options(selectinload(Restaurant.dishes))
    )
    restaurant = db.scalar(statement)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Restaurant not found",
        )

    dishes = eligible_dishes(current_user, restaurant.dishes)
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
