from dataclasses import dataclass
import re
from typing import Iterable, Literal

from backend.app.models.dish import Dish
from backend.app.models.user import User


@dataclass(frozen=True)
class GuardrailViolation(ValueError):
    """A stable, API-agnostic reason a dish does not meet user preferences."""

    code: str
    message: str

    def __str__(self) -> str:
        return self.message


_VALID_DIETS = {"veg", "jain", "eggetarian", "nonveg"}
_VALID_DISH_TYPES = {"veg", "egg", "nonveg"}


def _normalized_allergen(value: str) -> str:
    normalized = re.sub(r"[_-]+", " ", value.strip().casefold())
    normalized = " ".join(normalized.split())
    # The dataset uses singular labels such as "peanut", while user profiles
    # commonly contain the plural "peanuts". Normalize that simple variation.
    if normalized.endswith("s") and len(normalized) > 1:
        normalized = normalized[:-1]
    return normalized


def _dish_allergens(value: str | Iterable[str] | None) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        values = value.split(";")
    else:
        values = value
    return {_normalized_allergen(item) for item in values if isinstance(item, str) and item.strip()}


def dish_allergen_metadata_status(dish: Dish) -> Literal["listed", "unknown"]:
    """Report whether structured allergen metadata exists on a dish.

    An empty/null allergens field is unknown metadata — callers must not
    present it as guaranteed allergen-free or safe from cross-contact.
    """
    return "listed" if _dish_allergens(dish.allergens) else "unknown"


def validate_dish_for_user(user: User, dish: Dish) -> None:
    """Raise GuardrailViolation when a database dish violates a user's preferences.

    This function intentionally reads only dietary and allergen fields from the
    user and dish records; descriptions and other free text are not consulted.
    """
    diet = (user.diet or "").strip().casefold()
    if diet not in _VALID_DIETS:
        raise GuardrailViolation("unsupported_diet", "User diet preference is not supported.")

    dish_type = (dish.veg_type or "").strip().casefold()
    if dish_type not in _VALID_DISH_TYPES:
        raise GuardrailViolation("unsupported_dish_type", "Dish dietary category is not supported.")

    if diet == "veg" and dish_type != "veg":
        raise GuardrailViolation("diet_mismatch", "Dish does not meet the vegetarian preference.")
    if diet == "jain" and (dish_type != "veg" or not dish.jain_friendly):
        raise GuardrailViolation("diet_mismatch", "Dish is not Jain-friendly.")
    if diet == "eggetarian" and dish_type not in {"veg", "egg"}:
        raise GuardrailViolation("diet_mismatch", "Dish does not meet the eggetarian preference.")

    user_allergens = {
        _normalized_allergen(item)
        for item in (user.allergens or [])
        if isinstance(item, str) and item.strip()
    }
    matched_allergens = user_allergens & _dish_allergens(dish.allergens)
    if matched_allergens:
        raise GuardrailViolation(
            "allergen_match",
            "Dish contains an allergen listed in the user's preferences.",
        )
