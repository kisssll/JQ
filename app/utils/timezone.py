from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import settings


def get_salon_time(salon_timezone: Optional[str] = None) -> datetime:
    """Текущее время в часовом поясе салона (дефолт — зона продукта)."""
    return datetime.now(ZoneInfo(salon_timezone or settings.DEFAULT_TIMEZONE))


def localize_time(naive_dt: datetime, salon_timezone: Optional[str] = None) -> datetime:
    """Привязать наивное время к часовому поясу салона."""
    return naive_dt.replace(tzinfo=ZoneInfo(salon_timezone or settings.DEFAULT_TIMEZONE))


def format_access_deadline(value: datetime, tz_name: str | None) -> str:
    try:
        zone = ZoneInfo(tz_name or settings.DEFAULT_TIMEZONE)
    except (ValueError, ZoneInfoNotFoundError):
        zone = ZoneInfo("UTC")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return f"{value.astimezone(zone):%d.%m.%Y %H:%M:%S} ({zone.key})"
