from zoneinfo import ZoneInfo

from app.core.config import settings
from app.models.sport import SportOrganization


def sport_club_timezone(club: SportOrganization | None) -> ZoneInfo:
    config = club.payment_settings if club else None
    return ZoneInfo((config or {}).get("timezone") or settings.DEFAULT_TIMEZONE)
