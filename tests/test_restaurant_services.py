import csv
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.auth.dependencies import get_current_user
from backend.app.database import get_db
from backend.app.main import app
from backend.app.models.dish import Dish
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.services.eta import ETAUnavailable, calculate_eta_minutes
from backend.app.services.opening_hours import is_restaurant_open
from backend.app.services.restaurant_catalog import search_restaurants


def make_user(diet: str = "nonveg", allergens: list[str] | None = None) -> User:
    return User(
        id=7,
        name="Test User",
        email="test@example.com",
        password_hash="unused",
        is_active=True,
        city="Bengaluru",
        diet=diet,
        allergens=allergens or [],
    )


def make_dish(
    dish_id: str,
    *,
    veg_type: str = "veg",
    allergens: str | None = None,
    price: int = 250,
    jain_friendly: bool = True,
) -> Dish:
    return Dish(
        id=dish_id,
        restaurant_id="R001",
        name=f"Dish {dish_id}",
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        spice_level=2,
        allergens=allergens,
        price=price,
        prep_minutes=15,
        rating=4.2,
    )


def make_restaurant(
    restaurant_id: str,
    *,
    city: str = "Bengaluru",
    cuisine: str = "South Indian",
    rating: float = 4.0,
    hours: str = "10:00-23:00",
    is_open: bool = True,
    dishes: list[Dish] | None = None,
) -> Restaurant:
    return Restaurant(
        id=restaurant_id,
        name=f"Restaurant {restaurant_id}",
        city=city,
        cuisine=cuisine,
        description="must not be returned",
        lat=12.9,
        lng=77.6,
        rating=rating,
        open_hours=hours,
        is_open=is_open,
        price_band=2,
        dishes=dishes or [],
    )


def test_search_filters_by_city_and_cuisine_and_defaults_to_user_city():
    restaurants = [
        make_restaurant("R001", cuisine="South Indian", dishes=[make_dish("D1")]),
        make_restaurant("R002", city="Mumbai", cuisine="South Indian", dishes=[make_dish("D2")]),
        make_restaurant("R003", cuisine="Chinese", dishes=[make_dish("D3")]),
    ]

    matches = search_restaurants(restaurants, make_user(), cuisine="south indian")

    assert [match.restaurant.id for match in matches] == ["R001"]


def test_seeded_vegetarian_search_is_dietary_filter_not_exact_cuisine():
    data_dir = Path(__file__).resolve().parents[1] / "data"
    with (data_dir / "dishes.csv").open(encoding="utf-8-sig", newline="") as file:
        dish_rows = list(csv.DictReader(file))
    dishes_by_restaurant: dict[str, list[SimpleNamespace]] = {}
    for row in dish_rows:
        dishes_by_restaurant.setdefault(row["restaurant_id"], []).append(
            SimpleNamespace(
                id=row["id"],
                veg_type=row["veg_type"],
                jain_friendly=row["jain_friendly"].strip().casefold() == "true",
                allergens=row["allergens"].strip() or None,
                price=int(row["price"]),
            )
        )
    with (data_dir / "restaurants.csv").open(encoding="utf-8-sig", newline="") as file:
        restaurant_rows = list(csv.DictReader(file))
    restaurants = [
        SimpleNamespace(
            id=row["id"],
            city=row["city"],
            cuisine=row["cuisine"],
            rating=float(row["rating"]),
            open_hours=row["open_hours"],
            is_open=row["is_open"].strip().casefold() == "true",
            dishes=dishes_by_restaurant.get(row["id"], []),
        )
        for row in restaurant_rows
    ]
    user = make_user("veg")
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    for availability in ("any", "open", "closed"):
        baseline = search_restaurants(
            restaurants, user, city="Bengaluru", availability=availability, now=now
        )
        dietary_query = search_restaurants(
            restaurants,
            user,
            city="Bengaluru",
            cuisine="vegetarian",
            availability=availability,
            now=now,
        )
        assert [match.restaurant.id for match in dietary_query] == [
            match.restaurant.id for match in baseline
        ]
        assert all(
            dish.veg_type == "veg"
            for match in dietary_query
            for dish in match.eligible_dishes
        )
    assert search_restaurants(
        restaurants, user, city="Bengaluru", cuisine="South Indian", now=now
    )


@pytest.mark.parametrize(
    ("dietary_term", "expected"),
    [
        ("vegetarian", ["R001", "R002"]),
        ("jain", ["R001"]),
        ("eggetarian", ["R001", "R002", "R003"]),
        ("non-veg", ["R004"]),
    ],
)
def test_dietary_search_term_only_filters_authenticated_eligible_dishes(dietary_term, expected):
    restaurants = [
        make_restaurant("R001", dishes=[make_dish("D1", veg_type="veg", jain_friendly=True)]),
        make_restaurant("R002", dishes=[make_dish("D2", veg_type="veg", jain_friendly=False)]),
        make_restaurant("R003", dishes=[make_dish("D3", veg_type="egg")]),
        make_restaurant("R004", dishes=[make_dish("D4", veg_type="nonveg")]),
    ]

    matches = search_restaurants(restaurants, make_user("nonveg"), cuisine=dietary_term)

    assert [match.restaurant.id for match in matches] == expected


def test_dietary_search_cannot_expand_authenticated_profile_eligibility():
    restaurants = [
        make_restaurant("R001", dishes=[make_dish("D1", veg_type="veg")]),
        make_restaurant("R002", dishes=[make_dish("D2", veg_type="nonveg")]),
    ]

    matches = search_restaurants(restaurants, make_user("veg"), cuisine="non-veg")

    assert matches == []


def test_search_filters_by_minimum_rating():
    restaurants = [
        make_restaurant("R001", rating=3.9, dishes=[make_dish("D1")]),
        make_restaurant("R002", rating=4.5, dishes=[make_dish("D2")]),
    ]

    matches = search_restaurants(restaurants, make_user(), min_rating=4.0)

    assert [match.restaurant.id for match in matches] == ["R002"]


def test_search_filters_closed_restaurants_when_open_now_requested():
    restaurants = [
        make_restaurant("R001", is_open=True, dishes=[make_dish("D1")]),
        make_restaurant("R002", is_open=False, dishes=[make_dish("D2")]),
    ]

    matches = search_restaurants(
        restaurants,
        make_user(),
        open_now=True,
        now=datetime(2026, 1, 1, 12, 0),
    )

    assert [match.restaurant.id for match in matches] == ["R001"]


@pytest.mark.parametrize(
    ("availability", "expected"),
    [("any", ["R001", "R002"]), ("open", ["R001"]), ("closed", ["R002"])],
)
def test_search_filters_explicit_availability(availability, expected):
    restaurants = [
        make_restaurant("R001", is_open=True, dishes=[make_dish("D1")]),
        make_restaurant("R002", is_open=False, dishes=[make_dish("D2")]),
    ]

    matches = search_restaurants(
        restaurants,
        make_user(),
        availability=availability,
        now=datetime(2026, 1, 1, 12, 0),
    )

    assert [match.restaurant.id for match in matches] == expected


@pytest.mark.parametrize("availability", ["any", "open", "closed"])
def test_availability_keeps_city_and_dietary_allergen_filters(availability):
    restaurants = [
        make_restaurant("R001", dishes=[make_dish("D1", veg_type="veg")]),
        make_restaurant("R002", city="Mumbai", is_open=False, dishes=[make_dish("D2")]),
        make_restaurant("R003", is_open=False, dishes=[make_dish("D3", allergens="peanuts")]),
        make_restaurant("R004", is_open=False, dishes=[make_dish("D4", veg_type="nonveg")]),
        make_restaurant("R005", is_open=False, dishes=[make_dish("D5", veg_type="veg")]),
    ]
    expected = {"any": ["R001", "R005"], "open": ["R001"], "closed": ["R005"]}[availability]

    matches = search_restaurants(
        restaurants,
        make_user("veg", ["peanuts"]),
        city="Bengaluru",
        availability=availability,
        now=datetime(2026, 1, 1, 12, 0),
    )

    assert [match.restaurant.id for match in matches] == expected


def test_search_omits_restaurants_without_eligible_dishes():
    restaurants = [
        make_restaurant("R001", dishes=[make_dish("D1", veg_type="nonveg")]),
        make_restaurant("R002", dishes=[make_dish("D2", veg_type="veg")]),
    ]

    matches = search_restaurants(restaurants, make_user("veg"))

    assert [match.restaurant.id for match in matches] == ["R002"]


def test_search_max_price_uses_eligible_dish_price():
    restaurants = [
        make_restaurant("R001", dishes=[make_dish("D1", price=400)]),
        make_restaurant("R002", dishes=[make_dish("D2", price=300)]),
    ]

    matches = search_restaurants(restaurants, make_user(), max_price=350)

    assert [match.restaurant.id for match in matches] == ["R002"]


def test_search_diagnostics_count_each_filter_stage_without_changing_results():
    restaurants = [
        make_restaurant("R001", is_open=False, dishes=[make_dish("D1", price=100)]),
        make_restaurant("R002", dishes=[make_dish("D2", veg_type="nonveg")]),
        make_restaurant("R003", dishes=[make_dish("D3", allergens="peanuts")]),
        make_restaurant("R004", cuisine="Chinese", dishes=[make_dish("D4")]),
        make_restaurant("R005", rating=3.0, dishes=[make_dish("D5")]),
        make_restaurant("R006", dishes=[make_dish("D6", price=250)]),
        make_restaurant("R007", city="Mumbai", dishes=[make_dish("D7")]),
    ]
    diagnostics = []

    matches = search_restaurants(
        restaurants,
        make_user("veg", ["peanuts"]),
        city="Bengaluru",
        cuisine="South Indian",
        min_rating=4.0,
        max_price=200,
        availability="closed",
        on_diagnostics=diagnostics.append,
        now=datetime(2026, 1, 1, 12, 0),
    )

    assert [match.restaurant.id for match in matches] == ["R001"]
    assert diagnostics[0].__dict__ == {
        "restaurants_before_filtering": 7,
        "after_city_filtering": 6,
        "after_dietary_allergen_eligibility": 4,
        "after_cuisine_rating_price_filters": 1,
        "after_availability_filtering": 1,
    }


def test_menu_endpoint_returns_eligible_structured_dishes_and_404_for_unknown_id():
    restaurant = make_restaurant(
        "R001",
        dishes=[
            make_dish("D0001", veg_type="veg", allergens="dairy"),
            make_dish("D0002", veg_type="nonveg"),
            make_dish("D0003", veg_type="veg", allergens="peanut"),
        ],
    )
    user = make_user("veg", ["peanuts"])
    db = SimpleNamespace(
        scalar=lambda statement: restaurant
        if "R001" in statement.compile().params.values()
        else None
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    client = TestClient(app)
    try:
        response = client.get("/api/restaurants/R001/menu")
        missing = client.get("/api/restaurants/UNKNOWN/menu")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert [dish["id"] for dish in response.json()["dishes"]] == ["D0001"]
    assert "description" not in response.json()
    assert "description" not in response.json()["dishes"][0]
    assert missing.status_code == 404


@pytest.mark.parametrize(
    ("hours", "current", "expected"),
    [
        ("10:00-23:00", datetime(2026, 1, 1, 10, 0), True),
        ("10:00-23:00", datetime(2026, 1, 1, 23, 0), False),
        ("18:00-02:00", datetime(2026, 1, 1, 23, 30), True),
        ("18:00-02:00", datetime(2026, 1, 2, 1, 30), True),
        ("18:00-02:00", datetime(2026, 1, 2, 2, 0), False),
        ("invalid", datetime(2026, 1, 1, 12, 0), False),
    ],
)
def test_opening_hours(hours: str, current: datetime, expected: bool):
    assert is_restaurant_open(hours, True, now=current) is expected


def test_dataset_closed_flag_overrides_hours():
    assert not is_restaurant_open("10:00-23:00", False, now=datetime(2026, 1, 1, 12))


def test_aware_datetime_is_compared_in_india_local_time():
    utc_time = datetime(2026, 1, 1, 5, 30, tzinfo=timezone.utc)
    assert is_restaurant_open("10:00-23:00", True, now=utc_time)


def test_eta_known_coordinates_includes_prep_and_rounded_travel_time():
    assert calculate_eta_minutes(0, 0, 0, 0.1, prep_minutes=10) == 44


@pytest.mark.parametrize(
    "coordinates",
    [
        (None, 0, 0, 0),
        (0, None, 0, 0),
        (0, 0, None, 0),
        (0, 0, 0, None),
        (91, 0, 0, 0),
        (0, 181, 0, 0),
    ],
)
def test_eta_rejects_missing_or_invalid_coordinates(coordinates):
    with pytest.raises(ETAUnavailable, match="coordinates|Latitude|Longitude"):
        calculate_eta_minutes(*coordinates, prep_minutes=10)


def test_restaurants_endpoint_defaults_to_page_size_10_and_supports_explicit_pagination():
    restaurants = [
        make_restaurant(f"R{i:03d}", dishes=[make_dish(f"D{i:03d}", veg_type="veg")])
        for i in range(1, 16)
    ]
    user = make_user("veg", [])
    db = SimpleNamespace(scalars=lambda _statement: SimpleNamespace(all=lambda: restaurants))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    client = TestClient(app)
    try:
        default_page = client.get("/api/restaurants")
        page_two = client.get("/api/restaurants?page=2&page_size=10")
        explicit_20 = client.get("/api/restaurants?page_size=20")
    finally:
        app.dependency_overrides.clear()

    assert default_page.status_code == 200
    assert default_page.json()["page"] == 1
    assert default_page.json()["page_size"] == 10
    assert default_page.json()["total"] == 15
    assert len(default_page.json()["results"]) == 10

    assert page_two.status_code == 200
    assert page_two.json()["page"] == 2
    assert page_two.json()["page_size"] == 10
    assert page_two.json()["total"] == 15
    assert [item["id"] for item in page_two.json()["results"]] == [
        f"R{i:03d}" for i in range(11, 16)
    ]

    assert explicit_20.status_code == 200
    assert explicit_20.json()["page_size"] == 20
    assert len(explicit_20.json()["results"]) == 15
