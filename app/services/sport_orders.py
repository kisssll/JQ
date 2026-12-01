"""Индивидуальный заказ клуба подтверждает оператор по сохранённой переписке."""
from datetime import datetime, timezone
from decimal import Decimal
import re
import secrets
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.models import User, UserRole
from app.models.sport import (
    SPORT_OWNER_PERMISSIONS, SportGymMember, SportMembershipPlan, SportOrderRequest,
    SportOrganization, SportVenue,
)
from app.web.pages.legal import BUSINESS_OFFER_VERSION, PROCESSING_TERMS_VERSION

OrderText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ConfirmedSportOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: int = Field(gt=0)
    organization_id: int | None = Field(default=None, gt=0)
    representative: OrderText
    authority: OrderText
    order_email: EmailStr
    reference: OrderText
    functions: list[OrderText] = Field(min_length=1)
    key_functions: list[OrderText] = Field(min_length=1)
    limits: OrderText
    price_rub: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    timezone: OrderText
    renewal: OrderText
    offer_version: OrderText
    offer_confirmed: Literal[True]
    order_confirmed: Literal[True]
    accepted_at: AwareDatetime
    processing: Literal["accepted", "not_applicable"]
    processing_version: str | None = None
    processing_basis: OrderText

    @model_validator(mode="after")
    def check_terms(self):
        if self.ends_at <= self.starts_at or self.accepted_at > datetime.now(timezone.utc):
            raise ValueError("Проверьте срок заказа и время подтверждения.")
        if not set(self.key_functions).issubset(self.functions):
            raise ValueError("Ключевые функции должны входить в согласованный список.")
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Укажите часовой пояс заказа из базы IANA.") from exc
        if self.offer_version != BUSINESS_OFFER_VERSION:
            raise ValueError("Редакция оферты требует сверки.")
        expected = PROCESSING_TERMS_VERSION if self.processing == "accepted" else None
        if self.processing_version != expected:
            raise ValueError("Проверьте решение о применимости и редакцию поручения.")
        return self


_TRANSLIT_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _slugify_sport(text: str) -> str:
    lowered = text.lower()
    translit = "".join(_TRANSLIT_MAP.get(ch, ch) for ch in lowered)
    cleaned = re.sub(r"[^a-z0-9]+", "-", translit).strip("-")
    return cleaned or "gym"


async def activate_sport_order(db: AsyncSession, order: ConfirmedSportOrder, *, actor_id: int) -> int:
    actor = await db.get(User, actor_id)
    if not actor or actor.id != settings.BUSINESS_ORDER_OPERATOR_ID or not actor.is_active or not actor.has_role(UserRole.ADMIN):
        raise ValueError("Укажите действующий администраторский аккаунт оператора.")
    inquiry = await db.scalar(select(SportOrderRequest).where(
        SportOrderRequest.id == order.application_id
    ).with_for_update())
    if inquiry is None:
        raise ValueError("Заявка не найдена.")
    snapshot = order.model_dump(mode="json")
    if inquiry.recorded_at:
        if inquiry.order["terms"] == snapshot and inquiry.organization_id is not None:
            return inquiry.organization_id
        raise ValueError("По заявке уже зафиксирован заказ. Исходная редакция сохраняется.")
    details = inquiry.application
    if str(order.order_email).casefold() != details["email"].casefold():
        raise ValueError("Почта подтверждения должна совпадать с контактом заявки.")
    owner = await db.get(User, inquiry.applicant_id) if inquiry.applicant_id else None
    if not owner or not owner.is_active:
        raise ValueError("Представитель из заявки не имеет действующего аккаунта.")
    if order.organization_id is None:
        organization = await _create_club(db, owner, details, order)
    else:
        organization = await db.scalar(select(SportOrganization).where(
            SportOrganization.id == order.organization_id
        ).with_for_update())
        if not organization or organization.creator_id != owner.id:
            raise ValueError("Для продления проверьте владельца и кабинет из заявки.")
        if not organization.individual_order and order.starts_at > datetime.now(timezone.utc):
            raise ValueError("Первый индивидуальный заказ действующего клуба зафиксируйте в момент перехода.")
        organization.individual_order = True
        organization.subscription_status = "active"
        organization.subscription_expires_at = max(organization.subscription_expires_at or order.ends_at, order.ends_at)
    if owner.role not in (UserRole.ADMIN, UserRole.BUSINESS):
        owner.role = UserRole.BUSINESS
    inquiry.organization_id = organization.id
    inquiry.order = {"terms": snapshot, "recorded_by_user_id": actor_id}
    inquiry.starts_at = order.starts_at
    inquiry.ends_at = order.ends_at
    inquiry.recorded_at = datetime.now(timezone.utc)
    return organization.id


async def _create_club(db, owner, details, order):
    base_slug = _slugify_sport(details["name"])
    slug = f"{base_slug[:65]}-{secrets.token_hex(3)}"
    organization = SportOrganization(
        slug=slug,
        name=details["name"],
        city=details["city"],
        description=details["description"],
        address=details["address"],
        phone=details["phone"],
        email=details["email"],
        creator_id=owner.id,
        moderation_status="approved",
        is_published=True,
        individual_order=True,
        subscription_status="active", subscription_expires_at=order.ends_at,
        sort_order=100,
    )
    db.add(organization)
    await db.flush()
    # Права по умолчанию для создателя
    db.add(SportGymMember(
        organization_id=organization.id,
        user_id=owner.id,
        role="owner",
        permissions=SPORT_OWNER_PERMISSIONS,
        is_creator=True,
        is_active=True,
    ))
    db.add(SportVenue(
        organization_id=organization.id,
        name="Основной зал",
        address=details["address"],
        description="",
        hours="По расписанию групп",
        sort_order=0,
    ))
    db.add_all([
        SportMembershipPlan(
            organization_id=organization.id,
            code="trial",
            name="Пробная тренировка",
            price=0,
            unit="первое занятие",
            items=["Ознакомительная тренировка"],
            sort_order=0,
        ),
        SportMembershipPlan(
            organization_id=organization.id,
            code="base",
            name="Абонемент",
            price=0,
            unit="стоимость уточняется",
            items=["Условия уточнит администратор клуба"],
            sort_order=1,
        ),
    ])
    return organization
