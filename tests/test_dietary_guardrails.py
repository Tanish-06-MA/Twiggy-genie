import pytest

from backend.app.models.dish import Dish
from backend.app.models.user import User
from backend.app.services.dietary_guardrails import (
    GuardrailViolation,
    validate_dish_for_user,
)


def make_user(diet: str, allergens: list[str] | None = None) -> User:
    return User(
        id=1,
        name="Test User",
        email="test@example.com",
        password_hash="not-used",
        diet=diet,
        allergens=allergens or [],
        is_active=True,
        city="Bengaluru",
    )


def make_dish(
    veg_type: str = "veg",
    *,
    jain_friendly: bool = False,
    allergens: str | None = None,
) -> Dish:
    return Dish(
        id="D0001",
        restaurant_id="R001",
        name="Test Dish",
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        allergens=allergens,
        spice_level=1,
        price=100,
        prep_minutes=10,
        rating=4.0,
    )


def test_vegetarian_user_can_select_vegetarian_dish():
    validate_dish_for_user(make_user("veg"), make_dish("veg"))


def test_vegetarian_user_cannot_select_nonvegetarian_dish():
    with pytest.raises(GuardrailViolation, match="vegetarian preference"):
        validate_dish_for_user(make_user("veg"), make_dish("egg"))


def test_jain_user_can_select_jain_friendly_dish():
    validate_dish_for_user(make_user("jain"), make_dish("veg", jain_friendly=True))


def test_jain_user_cannot_select_non_jain_friendly_dish():
    with pytest.raises(GuardrailViolation, match="Jain-friendly"):
        validate_dish_for_user(make_user("jain"), make_dish("veg", jain_friendly=False))


def test_eggetarian_user_can_select_egg_dish():
    validate_dish_for_user(make_user("eggetarian"), make_dish("egg"))


def test_eggetarian_user_cannot_select_meat_dish():
    with pytest.raises(GuardrailViolation, match="eggetarian preference"):
        validate_dish_for_user(make_user("eggetarian"), make_dish("nonveg"))


@pytest.mark.parametrize("dish_type", ["veg", "egg", "nonveg"])
def test_nonvegetarian_user_can_select_any_dataset_dietary_category(dish_type: str):
    validate_dish_for_user(make_user("nonveg"), make_dish(dish_type))


def test_peanut_allergy_rejects_dataset_peanut_label():
    with pytest.raises(GuardrailViolation) as exc_info:
        validate_dish_for_user(make_user("veg", ["peanuts"]), make_dish(allergens="peanut;dairy"))
    assert exc_info.value.code == "allergen_match"


def test_peanut_allergy_allows_dish_without_peanuts():
    validate_dish_for_user(make_user("veg", ["peanuts"]), make_dish(allergens="dairy;soy"))


def test_multiple_allergens_reject_when_any_one_matches():
    with pytest.raises(GuardrailViolation) as exc_info:
        validate_dish_for_user(
            make_user("veg", ["peanuts", "  TREE NUTS "]),
            make_dish(allergens="dairy;tree_nut"),
        )
    assert exc_info.value.code == "allergen_match"


@pytest.mark.parametrize("dish_allergens", [None, ""])
def test_null_or_empty_dish_allergens_are_safe(dish_allergens: str | None):
    validate_dish_for_user(
        make_user("veg", ["peanuts"]),
        make_dish(allergens=dish_allergens),
    )


def test_allergen_matching_is_case_insensitive_and_whitespace_tolerant():
    with pytest.raises(GuardrailViolation) as exc_info:
        validate_dish_for_user(
            make_user("veg", ["  PEANUTS  "]),
            make_dish(allergens="dairy ;  Peanut "),
        )
    assert exc_info.value.code == "allergen_match"
