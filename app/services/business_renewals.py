"""Цена автопродления определяется подтверждённым заказом и уведомлениями."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, EmailStr, Field
from sqlalchemy import select

from app.core.config import settings
from app.models.models import BusinessRenewalNotice, Payment, PaymentKind, PaymentStatus
from app.services.tariffs import TARIFF_CATALOG


class LegacyRenewalTerms(BaseModel):
    salon_id: int = Field(gt=0)
    plan: str
    monthly_rub: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    order_email: EmailStr
    timezone: str
    reference: str = Field(min_length=1, max_length=255)


class PriceNotice(BaseModel):
    salon_id: int = Field(gt=0)
    new_amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    delivered_at: AwareDatetime
    effective_at: AwareDatetime
    order_email: EmailStr
    reference: str = Field(min_length=1, max_length=255)


def _time_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("Укажите часовой пояс заказа из базы IANA.") from exc


async def renewal_agreement(db, salon):
    if salon.renewal_agreement:
        return salon.renewal_agreement
    # Верификация сохраняла базовую цену отдельно. После автосписания сумма
    # на салоне могла включать разовую доплату. Учитываем её только если
    # сохранённые значения совпадают с исходной базовой ценой верификации.
    paid = Decimal(str(salon.subscription_amount or 0))
    if paid <= 0 or not salon.recurring_token:
        return None
    verification = await db.scalar(select(Payment).where(
        Payment.salon_id == salon.id, Payment.kind == PaymentKind.VERIFICATION,
        Payment.status.in_([PaymentStatus.SUCCEEDED, PaymentStatus.REFUNDED]),
        Payment.target_amount > 0, Payment.provider_transaction_id.is_not(None),
    ).order_by(Payment.created_at.desc(), Payment.id.desc()).limit(1))
    if not verification or paid != Decimal(str(verification.target_amount)):
        return None
    latest = await db.scalar(select(Payment).where(
        Payment.salon_id == salon.id, Payment.kind.in_([PaymentKind.RECURRENT, PaymentKind.SUBSCRIPTION_INITIAL]),
        Payment.status == PaymentStatus.SUCCEEDED, Payment.created_at > verification.created_at,
    ).order_by(Payment.created_at.desc(), Payment.id.desc()).limit(1))
    if latest and (latest.plan != verification.plan or paid != Decimal(str(latest.amount))):
        return None
    if verification.order_terms:
        return {**verification.order_terms, "key": f"payment:{verification.id}"}
    return {"key": f"payment:{verification.id}", "plan": verification.plan, "monthly_rub": f"{paid:.2f}",
            "timezone": salon.timezone or settings.DEFAULT_TIMEZONE, "order_email": salon.email,
            "source": "legacy_verification"}


async def renewal_price(db, salon, when: datetime):
    agreement = await renewal_agreement(db, salon)
    if not agreement:
        return None
    notice = await db.scalar(select(BusinessRenewalNotice).where(
        BusinessRenewalNotice.salon_id == salon.id, BusinessRenewalNotice.agreement_key == agreement["key"],
        BusinessRenewalNotice.effective_at <= when,
    ).order_by(BusinessRenewalNotice.effective_at.desc()).limit(1))
    return (notice.new_amount if notice else Decimal(agreement["monthly_rub"]), agreement, notice)


def confirm_legacy_renewal(salon, terms: LegacyRenewalTerms, actor_id: int) -> None:
    if salon.renewal_agreement or not salon.renewal_review_at or not salon.auto_renew:
        raise ValueError("Для ручной сверки нужен приостановленный заказ без подтверждённой цены.")
    if terms.plan not in TARIFF_CATALOG or not terms.reference.strip():
        raise ValueError("Проверьте тариф и ссылку на подтверждённые условия.")
    _time_zone(terms.timezone)
    salon.renewal_agreement = {
        "key": f"legacy:{uuid4().hex}", "plan": terms.plan, "monthly_rub": f"{terms.monthly_rub:.2f}",
        "order_email": str(terms.order_email), "timezone": terms.timezone,
        "source": "manual_legacy_review", "reference": terms.reference.strip(),
        "recorded_by_user_id": actor_id, "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    salon.renewal_review_at = None


async def record_price_notice(db, salon, notice: PriceNotice, actor_id: int) -> None:
    agreement = await renewal_agreement(db, salon)
    if not agreement or not agreement.get("order_email"):
        raise ValueError("Сначала сверьте действующий заказ и его почту.")
    if str(notice.order_email).casefold() != agreement["order_email"].casefold() or not notice.reference.strip():
        raise ValueError("Проверьте адрес заказа и подтверждение доставки.")
    zone = _time_zone(agreement["timezone"])
    earliest = (notice.delivered_at.astimezone(zone) + timedelta(days=15)).astimezone(timezone.utc)
    if notice.delivered_at > datetime.now(timezone.utc) or notice.effective_at < earliest:
        raise ValueError("До новой цены должно пройти не меньше 15 календарных дней после доставки уведомления.")
    if not salon.renewal_agreement:
        salon.renewal_agreement = agreement
    db.add(BusinessRenewalNotice(
        salon_id=salon.id, actor_id=actor_id, agreement_key=agreement["key"], order_email=str(notice.order_email),
        reference=notice.reference.strip(), new_amount=notice.new_amount, delivered_at=notice.delivered_at,
        effective_at=notice.effective_at,
    ))
