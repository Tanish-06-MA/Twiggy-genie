from dataclasses import dataclass
from math import asin, ceil, cos, isfinite, radians, sin, sqrt


EARTH_RADIUS_KM = 6371.0088
ASSUMED_AVERAGE_SPEED_KMH = 20


@dataclass(frozen=True)
class ETAUnavailable(ValueError):
    code: str
    message: str

    def __str__(self) -> str:
        return self.message


def calculate_eta_minutes(
    restaurant_lat: float | None,
    restaurant_lng: float | None,
    delivery_lat: float | None,
    delivery_lng: float | None,
    prep_minutes: int,
) -> int:
    """Return prep plus travel ETA using straight-line distance at 20 km/h.

    Coordinates must be supplied by the caller. No delivery location is
    inferred from the user's city or other profile fields.
    """
    coordinates = (restaurant_lat, restaurant_lng, delivery_lat, delivery_lng)
    if any(value is None or not isfinite(value) for value in coordinates):
        raise ETAUnavailable("invalid_coordinates", "ETA requires four valid coordinates.")
    if not (-90 <= restaurant_lat <= 90 and -90 <= delivery_lat <= 90):
        raise ETAUnavailable("invalid_coordinates", "Latitude must be between -90 and 90.")
    if not (-180 <= restaurant_lng <= 180 and -180 <= delivery_lng <= 180):
        raise ETAUnavailable("invalid_coordinates", "Longitude must be between -180 and 180.")
    if not isinstance(prep_minutes, int) or prep_minutes < 0:
        raise ETAUnavailable("invalid_prep_time", "Preparation time must be a non-negative integer.")

    lat1, lat2 = radians(restaurant_lat), radians(delivery_lat)
    delta_lat = lat2 - lat1
    delta_lng = radians(delivery_lng - restaurant_lng)
    haversine = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lng / 2) ** 2
    distance_km = 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, haversine)))
    travel_minutes = ceil(distance_km / ASSUMED_AVERAGE_SPEED_KMH * 60)
    return prep_minutes + travel_minutes
