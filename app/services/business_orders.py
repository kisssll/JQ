"""Предъявление и фиксация неизменных условий заказа бьюти."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import jwt

from app.core.config import settings
from app.services.tariffs import TARIFF_CATALOG
from app.web.pages.legal import BUSINESS_OFFER_VERSION
from app.web.tariff_presentation import plan_view

KEY_FUNCTIONS = ("Вход в кабинет", "Просмотр и ведение расписания", "Приём онлайн-записей")
QUOTE_AUDIENCE = "rumi-business-order"
QUOTE_TTL = timedelta(minutes=15)


def build_terms(*, salon, action, plan, masters, months, monthly, extra, contact_email, trial_days=0):
    plan_info = plan_view(plan)
    seat_limit = TARIFF_CATALOG[plan].max_employees or {"business": 10, "corporate": 20}[plan]
    features = list(dict.fromkeys((*KEY_FUNCTIONS, *plan_info["order_functions"])))
    total = (monthly * months + extra).quantize(Decimal("0.01"))
    return {
        "direction": "beauty",
        "salon_id": salon.id,
        "salon_name": salon.name,
        "order_email": contact_email,
        "action": action,
        "plan": plan,
        "plan_name": plan_info["name"],
        "functions": features,
        "key_functions": list(KEY_FUNCTIONS),
        "active_masters": masters,
        "staff_limit": seat_limit,
        "months": months,
        "paid_days": months * 30,
        "trial_days": trial_days,
        "monthly_rub": f"{monthly:.2f}",
        "extra_rub": f"{extra:.2f}",
        "total_rub": f"{total:.2f}",
        "timezone": salon.timezone or settings.DEFAULT_TIMEZONE,
        "previous_period_ends_at": salon.subscription_expires_at.isoformat() if salon.subscription_expires_at else None,
        "starts_rule": "После подтверждения оплаты или окончания уже действующего срока, если оно позже.",
        "renewal": (
            "Разовая оплата. Действующая настройка автопродления сохраняется."
            if action == "manual" else
            "Каждые 30 дней по согласованной цене. Доплаты подтверждаются отдельно. Отключается во вкладке «Тариф»."
        ),
        "offer_version": BUSINESS_OFFER_VERSION,
        "processing_version": (salon.booking_agreement or {}).get("processing_version"),
    }


def sign_quote(terms: dict, actor_id: int, now: datetime) -> str:
    return jwt.encode(
        {"aud": QUOTE_AUDIENCE, "sub": str(actor_id), "jti": uuid4().hex,
         "as_of": now.isoformat(), "exp": now + QUOTE_TTL, "terms": terms},
        settings.SECRET_KEY, algorithm="HS256",
    )


def read_quote(token: str | None, actor_id: int) -> dict:
    if not token:
        raise ValueError("Посмотрите условия заказа и подтвердите оферту перед оплатой.")
    try:
        return jwt.decode(token, settings.SECRET_KEY, audience=QUOTE_AUDIENCE, subject=str(actor_id),
                          algorithms=["HS256"], options={"require": ["exp", "aud", "sub", "jti"]})
    except jwt.InvalidTokenError as exc:
        raise ValueError("Условия заказа устарели. Запросите их снова.") from exc


def confirmed_terms(terms: dict, actor_id: int) -> dict:
    return {**terms, "accepted_by_user_id": actor_id, "accepted_at": datetime.now(timezone.utc).isoformat()}
