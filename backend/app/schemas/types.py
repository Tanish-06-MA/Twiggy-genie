from datetime import datetime, timezone
from typing import Annotated

from pydantic import BeforeValidator


def _as_utc_datetime(value: datetime) -> datetime:
    """Treat legacy naive UTC database timestamps as timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


UtcDateTime = Annotated[datetime, BeforeValidator(_as_utc_datetime)]
