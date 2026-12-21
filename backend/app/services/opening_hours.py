from datetime import datetime, time
from zoneinfo import ZoneInfo


RESTAURANT_TIMEZONE = ZoneInfo("Asia/Kolkata")


def is_restaurant_open(
    open_hours: str | None,
    is_open: bool,
    *,
    now: datetime | None = None,
) -> bool:
    """Check a restaurant's ``HH:MM-HH:MM`` local hours and availability flag.

    The start is inclusive and the end is exclusive. Invalid or missing hours
    are treated as closed. ``now`` is injectable so callers and tests can use
    a specific local time without depending on the system clock.
    """
    if not is_open or not open_hours:
        return False
    try:
        start_text, end_text = open_hours.strip().split("-", maxsplit=1)
        start = time.fromisoformat(start_text)
        end = time.fromisoformat(end_text)
    except (ValueError, AttributeError):
        return False

    if start == end:
        return False

    current_datetime = now or datetime.now(RESTAURANT_TIMEZONE)
    if current_datetime.tzinfo is not None:
        current_datetime = current_datetime.astimezone(RESTAURANT_TIMEZONE)
    current = current_datetime.time().replace(tzinfo=None)
    if start < end:
        return start <= current < end
    return current >= start or current < end
