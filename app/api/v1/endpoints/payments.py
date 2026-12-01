# app/api/v1/endpoints/payments.py
"""Оплата бизнес-подписок через Т-Кассу (Т-Бизнес/Тинькофф).

Два «человеческих» эндпоинта готовят платёж (/business/init на чек-ауте,
/business/manual-charge из кабинета) и возвращают payment_url — на неё
достаточно перенаправить браузер, никакого JS-виджета не нужно. Сам платёж
всегда идёт на стороне Т-Кассы (номер карты сервер не видит). Источник
истины по факту оплаты — вебхук /tkassa/notify, а не то, куда вернулся
браузер (SuccessURL можно открыть и не оплатив — это просто UX-адрес).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_salon_permission, get_current_user, get_salon_membership
from app.core.config import settings
from app.core.worker import get_arq_pool
from app.db.session import get_db
from app.models.models import (
    Master, Payment, PaymentKind, PaymentStatus, Salon, SalonPanelMode, SalonSubscriptionStatus,
    SubscriptionTier, User,
)
from app.services.receipts import subscription_receipt, verification_receipt
from app.services.business_orders import build_terms, confirmed_terms, read_quote, sign_quote
from app.services.tkassa import TKassaClient, TKassaError, verify_notification
from app.services.tariffs import (
    MODEL_TARIFF_CATALOG, TariffError, compute_amount, resolve_plan_for_employee_count,
)

logger = logging.getLogger(__name__)
router = APIRouter()

TRIAL_DAYS = 14
#: Мастер-одиночка получает год (решение 0019, п. 5): на это обещание он
#: приходит с лендинга /dlya-masterov и из личных писем владельца. Салон с
#: командой и модель остаются на 14 днях. Развилка делается по panel_mode в
#: момент выдачи, потому что отдельного пути регистрации у мастера нет — он
#: заводится как салон в режиме «работаю один».
SOLO_TRIAL_DAYS = 365
VERIFICATION_AMOUNT = Decimal("1.00")
# Потолок предоплаты — чисто инженерная страховка от абсурдных сроков
# (10 лет), продуктового ограничения тут нет.
MAX_PREPAY_MONTHS = 120

_SUCCESS_STATUSES = {"CONFIRMED"}
_FAILURE_STATUSES = {"REJECTED", "DEADLINE_EXPIRED", "CANCELED", "AUTH_FAIL"}
# Возврат денег: REFUNDED — после расчёта, REVERSED — отмена до него,
# PARTIAL_REFUNDED — частичный. Раньше эти статусы не обрабатывались вовсе:
# клиент возвращал деньги в банке, а оплаченный период у него оставался.
from app.services.refunds import REFUND_STATUSES as _REFUND_STATUSES


def _require_enabled() -> None:
    if not settings.TKASSA_ENABLED:
        raise HTTPException(status_code=503, detail="Оплата тарифов пока не подключена")


def _notify_urls(kind: str) -> tuple[str, str, str]:
    """kind: 'business' (владелец салона) | 'model' — разные адреса
    возврата после оплаты, вебхук на оба общий (/tkassa/notify)."""
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    if kind == "business":
        return_url = f"{base}/business/dashboard?tab=billing&payment="
    else:
        return_url = f"{base}/model/join?payment="
    return (
        f"{base}/api/v1/payments/tkassa/notify",
        f"{return_url}success",
        f"{return_url}fail",
    )


class OrderAcceptance(BaseModel):
    quote_token: Optional[str] = Field(default=None, max_length=16000)
    order_accepted: bool = False
    order_email: Optional[EmailStr] = None


class InitPaymentRequest(OrderAcceptance):
    salon_id: int
    plan: str
    auto_renew: bool
    employee_count: Optional[int] = None
    # Почта для кассового чека. Указана — сохраняем в салон и больше не
    # спрашиваем; пусто — чек уедет SMS-кой на телефон владельца.
    receipt_email: Optional[str] = None


class ManualChargeRequest(OrderAcceptance):
    salon_id: int
    receipt_email: Optional[str] = None
    # За сколько месяцев платим вперёд. 1 — обычная помесячная оплата;
    # больше — предоплата (доступ продлевается на весь оплаченный срок).
    months: int = 1


class CancelAutoRenewRequest(BaseModel):
    salon_id: int


class EnableAutoRenewRequest(OrderAcceptance):
    salon_id: int


class BusinessOrderRequest(BaseModel):
    salon_id: int
    action: Literal["manual", "trial_renewal", "enable_renewal"]
    months: int = 1
    plan: Optional[str] = None
    employee_count: Optional[int] = None
    order_email: Optional[EmailStr] = None


def _adopt_receipt_email(salon, value: Optional[str]) -> None:
    """Запомнить почту, указанную на чек-ауте, — чтобы чек приходил туда и
    дальше, а спрашивать второй раз не приходилось. Пустую строку игнорируем:
    поле необязательное, и очищать уже сохранённый адрес она не должна."""
    email = (value or "").strip()
    if email and "@" in email and email != (salon.email or ""):
        salon.email = email[:255]


@router.post("/business/init")
async def init_business_payment(
    body: InitPaymentRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Выбор тарифа сразу после /api/v1/business/apply.

    auto_renew=False — включает 14-дневный триал, в Т-Кассу не ходим вообще
    (списывать нечего, пока владелец сам не оплатит вручную в кабинете —
    см. /business/manual-charge).

    auto_renew=True — заводит верификационный платёж на 1₽ с Recurrent=Y:
    после успешной оплаты Т-Касса привязывает карту и присылает RebillId
    (см. app.tasks.finalize_tkassa_verification) — этот рубль сразу
    возвращается клиенту, а RebillId остаётся для будущих автосписаний
    (см. app.tasks.charge_due_subscriptions). Деньги в течение 14 дней
    не трогаем — само автосписание начнётся только после trial_ends_at.
    """
    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id, with_for_update=True)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    try:
        amount = compute_amount(body.plan, body.employee_count)
    except TariffError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    from app.services.subscription import has_access, start_trial, trial_available

    # Живую подписку не трогаем: раньше повторный init затирал оплаченный
    # период датой триала — то есть портил уже купленный доступ.
    if has_access(salon):
        raise HTTPException(
            status_code=409,
            detail="Тариф уже подключён — сменить его можно во вкладке «Тариф»",
        )
    # Бесплатный период даётся один раз на салон; повторно — только руками
    # админа (см. админ-панель).
    if not trial_available(salon):
        raise HTTPException(
            status_code=409,
            detail="Бесплатный период уже использован — оплатите тариф в кабинете",
        )

    active_masters = (await db.execute(
        select(func.count(Master.id)).where(
            Master.salon_id == salon.id, Master.is_active == True,  # noqa: E712
        )
    )).scalar() or 0

    quote = None
    if body.auto_renew:
        order_request = BusinessOrderRequest(salon_id=salon.id, action="trial_renewal", plan=body.plan,
                                             employee_count=body.employee_count, order_email=body.order_email)
        quote, terms = await _accept_business_order(db, salon, current_user, body, order_request)

    now = datetime.now(timezone.utc)
    salon.business_tier = body.plan
    salon.auto_renew = body.auto_renew
    salon.subscription_status = SalonSubscriptionStatus.TRIALING
    days = SOLO_TRIAL_DAYS if salon.panel_mode == SalonPanelMode.SOLO else TRIAL_DAYS
    trial_ends_at = start_trial(salon, days, now, active_masters=active_masters)

    if not body.auto_renew:
        await db.commit()
        return {"requires_payment": False, "redirect": "/business/dashboard?trial=1"}

    _require_enabled()
    _adopt_receipt_email(salon, body.receipt_email)
    _adopt_receipt_email(salon, terms["order_email"])
    payment = Payment(
        salon_id=salon.id, plan=body.plan, kind=PaymentKind.VERIFICATION,
        amount=float(VERIFICATION_AMOUNT), target_amount=float(amount),
        invoice_id=quote["jti"], order_terms=confirmed_terms(terms, current_user.id),
    )
    db.add(payment)
    await db.flush()

    notification_url, success_url, fail_url = _notify_urls("business")
    email, phone = await _receipt_contacts(db, salon, "business")
    receipt = verification_receipt(amount_rub=VERIFICATION_AMOUNT, email=email, phone=phone)
    payment.receipt_status = "pending" if receipt else "none"
    try:
        client = TKassaClient()
        result = await client.init(
            order_id=payment.invoice_id, amount_rub=VERIFICATION_AMOUNT,
            description=f"Верификация карты — тариф «{body.plan}» (Руми)",
            notification_url=notification_url, success_url=success_url, fail_url=fail_url,
            recurrent=True, customer_key=str(salon.id),
            client_ip=request.client.host if request.client else None,
            receipt=receipt,
        )
    except TKassaError as exc:
        await db.rollback()
        raise HTTPException(status_code=502, detail=f"Не удалось создать платёж в Т-Кассе: {exc}")

    payment.provider_transaction_id = result.payment_id
    await db.commit()
    return {"requires_payment": True, "payment_url": result.payment_url}


async def _receipt_contacts(db: AsyncSession, target, kind: str) -> tuple[Optional[str], Optional[str]]:
    """Куда касса отправит чек: почта салона → почта владельца, телефон —
    всегда. Телефон есть у каждого (модель телефон-центрична), а почты у
    салонов сегодня нет почти ни у кого, поэтому он и держит доставку."""
    if kind == "business":
        owner = None
        if getattr(target, "creator_id", None):
            owner = await db.get(User, target.creator_id)
        email = (getattr(target, "email", None) or (owner.email if owner else None))
        phone = owner.phone if owner else None
        return email, phone
    return getattr(target, "email", None), getattr(target, "phone", None)


async def _business_order_terms(db, salon, body: BusinessOrderRequest, at: datetime):
    from app.services.subscription import settle_proration

    if not salon.booking_agreement:
        raise HTTPException(status_code=409, detail="Подтвердите оферту и поручение во вкладке «Тариф».")
    active_masters = await db.scalar(select(func.count(Master.id)).where(
        Master.salon_id == salon.id, Master.is_active.is_(True),
    ))
    trial_days = 0
    extra = Decimal("0.00")
    if body.action == "manual":
        if not salon.business_tier:
            raise HTTPException(status_code=400, detail="Сначала выберите тариф")
        if not 1 <= body.months <= MAX_PREPAY_MONTHS:
            raise HTTPException(status_code=400, detail=f"Выберите срок от 1 до {MAX_PREPAY_MONTHS} месяцев.")
        if salon.proration_from and salon.proration_from > at:
            raise HTTPException(status_code=409, detail="Доплата изменилась. Запросите новый расчёт.")
        plan = resolve_plan_for_employee_count(active_masters)
        extra = Decimal(str(settle_proration(salon, at)))
    elif body.action == "trial_renewal":
        plan = body.plan
        active_masters = body.employee_count if body.employee_count is not None else active_masters
        trial_days = SOLO_TRIAL_DAYS if salon.panel_mode == SalonPanelMode.SOLO else TRIAL_DAYS
    else:
        plan = salon.business_tier
    try:
        monthly = compute_amount(plan, active_masters)
    except TariffError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    contact_email, _ = await _receipt_contacts(db, salon, "business")
    contact_email = body.order_email or contact_email
    if body.action != "manual" and not contact_email:
        raise HTTPException(status_code=400, detail="Укажите почту для уведомлений об автопродлении.")
    return build_terms(salon=salon, action=body.action, plan=plan, masters=active_masters,
                       months=body.months if body.action == "manual" else 1, monthly=monthly,
                       extra=extra, contact_email=contact_email, trial_days=trial_days)


@router.post("/business/order")
async def quote_business_order(body: BusinessOrderRequest, current_user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)):
    _require_enabled()
    await _check_order_member(db, current_user, body.salon_id)
    salon = await db.get(Salon, body.salon_id)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    now = datetime.now(timezone.utc)
    terms = await _business_order_terms(db, salon, body, now)
    actor_id = current_user.id
    await db.rollback()
    return {"terms": terms, "quote_token": sign_quote(terms, actor_id, now)}


async def _check_order_member(db, actor, salon_id):
    membership = await check_salon_permission(db, actor, salon_id, "manage_tariff")
    if membership is None:
        membership = await get_salon_membership(db, actor.id, salon_id)
        if membership is None or not (membership.is_creator or membership.permissions.get("manage_tariff")):
            raise HTTPException(status_code=403, detail="Оформить заказ может уполномоченный участник кабинета.")


async def _accept_business_order(db, salon, actor, acceptance, body: BusinessOrderRequest):
    await _check_order_member(db, actor, salon.id)
    if not acceptance.order_accepted:
        raise HTTPException(status_code=400, detail="Подтвердите условия заказа и редакцию оферты.")
    try:
        quote = read_quote(acceptance.quote_token, actor.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    existing = await db.scalar(select(Payment.id).where(Payment.invoice_id == quote["jti"]))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Платёж по этому заказу уже подготовлен.")
    terms = await _business_order_terms(db, salon, body, datetime.fromisoformat(quote["as_of"]))
    if quote["terms"] != terms:
        raise HTTPException(status_code=409, detail="Условия заказа изменились. Проверьте новый расчёт.")
    return quote, terms


def _plan_title(plan: str, catalog=None) -> str:
    """Человеческое имя тарифа для чека: в Description исторически уходит
    машинный код (lite/business), а в чеке «тариф "lite"» выглядит дико."""
    from app.services.tariffs import MODEL_TARIFF_CATALOG, TARIFF_CATALOG

    tariff = (catalog or TARIFF_CATALOG).get(plan) or MODEL_TARIFF_CATALOG.get(plan)
    return tariff.name if tariff else plan


@router.post("/business/manual-charge")
async def manual_business_charge(
    body: ManualChargeRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Разовая ручная оплата тарифа (кнопка «Оплатить» в кабинете) — и для
    владельцев без автопродления каждый месяц, и как «оплатить досрочно» для
    остальных. RebillId не запрашиваем — обычный одноразовый платёж.

    Тариф на каждую оплату пересчитывается заново по фактическому числу
    активных мастеров (см. resolve_plan_for_employee_count) — салон стартует
    с выбранного вручную тарифа, а дальше сам «дорастает»/«сжимается» вместе
    со штатом, без ручного переключения."""
    _require_enabled()
    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id, with_for_update=True)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    order_request = BusinessOrderRequest(salon_id=salon.id, action="manual", months=body.months,
                                         order_email=body.order_email)
    quote, terms = await _accept_business_order(db, salon, current_user, body, order_request)
    plan, months = terms["plan"], terms["months"]
    monthly, amount = Decimal(terms["monthly_rub"]), Decimal(terms["total_rub"])
    _adopt_receipt_email(salon, body.receipt_email)
    payment = Payment(
        salon_id=salon.id, plan=plan, kind=PaymentKind.MANUAL,
        amount=float(amount), months=months, invoice_id=quote["jti"], order_terms=confirmed_terms(terms, current_user.id),
    )
    db.add(payment)
    await db.flush()

    notification_url, success_url, fail_url = _notify_urls("business")
    email, phone = await _receipt_contacts(db, salon, "business")
    receipt = subscription_receipt(
        total_rub=amount, monthly_rub=monthly, months=months,
        plan_title=_plan_title(plan), email=email, phone=phone,
    )
    payment.receipt_status = "pending" if receipt else "none"
    try:
        client = TKassaClient()
        result = await client.init(
            order_id=payment.invoice_id, amount_rub=amount,
            description=f"Оплата тарифа «{_plan_title(plan)}» — Руми",
            notification_url=notification_url, success_url=success_url, fail_url=fail_url,
            client_ip=request.client.host if request.client else None,
            receipt=receipt,
        )
    except TKassaError as exc:
        await db.rollback()
        raise HTTPException(status_code=502, detail=f"Не удалось создать платёж в Т-Кассе: {exc}")

    payment.provider_transaction_id = result.payment_id
    await db.commit()
    return {"payment_url": result.payment_url}


@router.post("/business/cancel-auto-renew")
async def cancel_auto_renew(
    body: CancelAutoRenewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Отключает автопродление. У Т-Кассы нет объекта «подписка» на её
    стороне — отменять там нечего, просто перестаём сами вызывать Charge
    (см. app.tasks.charge_due_subscriptions). Доступ по уже оплаченному
    периоду не трогаем — сгорает сам по subscription_expires_at."""
    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    salon.auto_renew = False
    salon.recurring_token = None
    await db.commit()
    return {"ok": True}



class ChangePlanRequest(BaseModel):
    salon_id: int
    plan: str


@router.post("/business/change-plan")
async def change_business_plan(
    body: ChangePlanRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Смена тарифа владельцем в любой момент.

    Раньше выбор тарифа был доступен только при подключении (статус NONE), а
    дальше план молча пересчитывался по числу мастеров при каждой оплате.
    Теперь владелец меняет тариф сам: повышение — без ограничений, понижение —
    не чаще раза в 3 месяца (защита от игры «нанял-уволил»).

    Деньги сейчас не списываем: новый тариф вступает в силу со следующего
    счёта, а разница за остаток текущего месяца копится в pending_proration.
    """
    from app.services.subscription import (
        SubscriptionError, ensure_can_change_plan, is_downgrade, register_plan_change,
    )

    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    try:
        ensure_can_change_plan(salon, body.plan)
    except SubscriptionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    active_masters = (await db.execute(
        select(func.count(Master.id)).where(
            Master.salon_id == salon.id, Master.is_active == True,  # noqa: E712
        )
    )).scalar() or 0

    previous = salon.business_tier
    if is_downgrade(previous, body.plan):
        salon.last_downgrade_at = datetime.now(timezone.utc)
        salon.business_tier = body.plan
    else:
        # Повышение: доплата только за превышение уже покрытого уровня —
        # иначе цикл «повысил → понизил → повысил» начислял её повторно.
        register_plan_change(salon, body.plan, active_masters)
    await db.commit()
    return {
        "ok": True, "plan": salon.business_tier,
        "pending_proration": float(salon.pending_proration or 0),
    }


@router.post("/business/enable-auto-renew")
async def enable_auto_renew(
    body: EnableAutoRenewRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Включить автопродление обратно (и/или перепривязать карту).

    Раньше путь был односторонним: отменить автопродление можно, а вернуть —
    нет. Заводим верификационный платёж на 1₽ с Recurrent=Y, как при первом
    подключении: он вернётся, а RebillId останется для будущих списаний.
    """
    _require_enabled()
    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id, with_for_update=True)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    if not salon.business_tier:
        raise HTTPException(status_code=400, detail="Сначала выберите тариф")

    order_request = BusinessOrderRequest(salon_id=salon.id, action="enable_renewal", order_email=body.order_email)
    quote, terms = await _accept_business_order(db, salon, current_user, body, order_request)
    amount = Decimal(terms["monthly_rub"])
    _adopt_receipt_email(salon, terms["order_email"])

    payment = Payment(
        salon_id=salon.id, plan=salon.business_tier, kind=PaymentKind.VERIFICATION,
        amount=float(VERIFICATION_AMOUNT), target_amount=float(amount),
        invoice_id=quote["jti"], order_terms=confirmed_terms(terms, current_user.id),
    )
    db.add(payment)
    await db.flush()

    notification_url, success_url, fail_url = _notify_urls("business")
    bind_email, bind_phone = await _receipt_contacts(db, salon, "business")
    payment.receipt_status = "pending" if (bind_email or bind_phone) else "none"
    try:
        client = TKassaClient()
        result = await client.init(
            order_id=payment.invoice_id, amount_rub=VERIFICATION_AMOUNT,
            description=f"Привязка карты — тариф «{_plan_title(salon.business_tier)}» (Руми)",
            notification_url=notification_url, success_url=success_url, fail_url=fail_url,
            recurrent=True, customer_key=str(salon.id),
            client_ip=request.client.host if request.client else None,
            receipt=verification_receipt(
                amount_rub=VERIFICATION_AMOUNT, email=bind_email, phone=bind_phone,
            ),
        )
    except TKassaError as exc:
        await db.rollback()
        raise HTTPException(status_code=502, detail=f"Не удалось создать платёж в Т-Кассе: {exc}")

    payment.provider_transaction_id = result.payment_id
    salon.auto_renew = True
    await db.commit()
    return {"requires_payment": True, "payment_url": result.payment_url}


@router.post("/business/cancel-subscription")
async def cancel_subscription(
    body: CancelAutoRenewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Полный отказ от подписки (в отличие от отмены автопродления).

    Доступ не отбираем задним числом: оплаченный период салон дорабатывает,
    после чего выпадает из ленты по access_until.
    """
    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    salon.auto_renew = False
    salon.recurring_token = None
    salon.subscription_status = SalonSubscriptionStatus.CANCELED
    await db.commit()
    return {"ok": True, "access_until": salon.access_until.isoformat() if salon.access_until else None}


class CustomTariffRequest(BaseModel):
    salon_id: int
    comment: str = ""


@router.post("/business/custom-request")
async def request_custom_tariff(
    body: CustomTariffRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Заявка на индивидуальный тариф (>20 мастеров): самостоятельной оплаты
    для него нет, дальше решает продавец — шлём заявку админам."""
    await check_salon_permission(db, current_user, body.salon_id, "manage_tariff")
    salon = await db.get(Salon, body.salon_id)
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    active_masters = (await db.execute(
        select(func.count(Master.id)).where(
            Master.salon_id == salon.id, Master.is_active == True,  # noqa: E712
        )
    )).scalar() or 0
    try:
        from app.services.notifications import notify_admins
        await notify_admins(
            db, "Заявка на индивидуальный тариф",
            f"Салон «{salon.name}» (id={salon.id}), активных мастеров: {active_masters}, "
            f"телефон {salon.phone}. Комментарий: {body.comment.strip() or '—'}",
        )
    except Exception:
        logger.exception("request_custom_tariff(%s): заявка не отправлена", salon.id)
    return {"ok": True}


# ── Legacy endpoints тарифа модели (подключение и оплата отключены) ─────────


class InitModelPaymentRequest(BaseModel):
    plan: str
    auto_renew: bool


@router.post("/model/init")
async def init_model_payment(
    body: InitModelPaymentRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Отключённый legacy endpoint: моделям не требуется платный тариф."""
    raise HTTPException(
        status_code=410,
        detail="Тарифы моделей отключены. Участие в моделинге бесплатное.",
    )


@router.post("/model/manual-charge")
async def manual_model_charge(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Отключённый legacy endpoint: повторная оплата модели невозможна."""
    raise HTTPException(
        status_code=410,
        detail="Оплата тарифа модели отключена. Участие в моделинге бесплатное.",
    )


@router.post("/model/cancel-auto-renew")
async def cancel_model_auto_renew(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    current_user.auto_renew = False
    current_user.recurring_token = None
    await db.commit()
    return {"ok": True}


# ── Вебхук Т-Кассы ──────────────────────────────────────────────────────────


async def _target_for_payment(db: AsyncSession, payment: Payment, *, lock: bool = False):
    """Salon или User, на кого заведён платёж, + метка для текстов/редиректов.
    Оба типа несут одинаковый набор полей подписки (subscription_status,
    auto_renew, trial_ends_at, subscription_expires_at, recurring_token,
    subscription_amount, card_last4) — код ниже работает с любым из них."""
    if payment.salon_id:
        return await db.get(Salon, payment.salon_id, with_for_update=lock), "business"
    return await db.get(User, payment.user_id, with_for_update=lock), "model"


def _target_label(target, kind: str) -> str:
    if kind == "business":
        return f"Салон «{target.name}» (id={target.id}), тариф «{target.business_tier}»"
    plan = target.subscription_tier.value if target.subscription_tier else "?"
    return f"Модель {target.full_name or target.id} (id={target.id}), тариф «{plan}»"


async def _announce_payment(db: AsyncSession, payment: Payment, target, kind: str) -> None:
    """Сказать владельцу, что оплата прошла. Раньше система молчала про успех
    — при автосписании человек узнавал о деньгах только из выписки банка.

    Месячная цена восстанавливается из суммы и срока: доплата за рост штата
    (pending_proration) уже «зашита» в общую сумму платежа, и без этого
    вычитания расшифровка врала бы.
    """
    from app.services.payment_notice import notify_payment_success

    months = max(1, int(payment.months or 1))
    total = Decimal(str(payment.amount or 0))
    terms = payment.order_terms or {}
    monthly = Decimal(terms.get("monthly_rub") or str(target.subscription_amount or 0))
    if monthly <= 0 or monthly * months > total:
        monthly = (total / months).quantize(Decimal("0.01"))

    email, phone = await _receipt_contacts(db, target, kind)
    catalog = None if kind == "business" else MODEL_TARIFF_CATALOG
    await notify_payment_success(
        db, target, kind,
        plan_title=terms.get("plan_name") or _plan_title(payment.plan or "", catalog),
        monthly=monthly, months=months, total=total,
        access_until=getattr(target, "access_until", None),
        receipt_to=(email or phone) if payment.receipt_status != "none" else None,
        salon_email=getattr(target, "email", None) if kind == "business" else None,
        order_timezone=terms.get("timezone"),
    )


@router.post("/tkassa/notify")
async def tkassa_notify(request: Request, db: AsyncSession = Depends(get_db)):
    """Единственный урл уведомлений (в личном кабинете Т-Кассы указывается
    один адрес — в отличие от CloudPayments-подобных касс с урлом на каждый
    тип события, здесь тип события — это поле Status внутри одного и того же
    JSON). Обслуживает и оплату салонов, и оплату «модели» — платёж несёт
    ровно один из salon_id/user_id (см. Payment.__table_args__), остальное
    определяется по нему. Ответ — ровно текст "OK", иначе Т-Касса повторит
    доставку до 100 раз."""
    # Т-Касса шлёт JSON, но на кривом/не-JSON теле (или form-encoded при
    # ретраях) раньше падали 500 — касса такое повторяет до 100 раз.
    try:
        payload = await request.json()
    except Exception:
        logger.warning("tkassa/notify: тело не разобрано как JSON")
        return PlainTextResponse("", status_code=400)
    if not isinstance(payload, dict):
        return PlainTextResponse("", status_code=400)

    if not settings.TKASSA_ENABLED or payload.get("TerminalKey") != settings.TKASSA_TERMINAL_KEY:
        return PlainTextResponse("", status_code=401)
    if not verify_notification(payload):
        logger.error("tkassa/notify: неверная подпись Token: %r", payload)
        return PlainTextResponse("", status_code=401)

    order_id = payload.get("OrderId")
    payment_id = str(payload.get("PaymentId") or "")
    status = payload.get("Status") or ""
    success = bool(payload.get("Success"))

    payment = (
        await db.execute(select(Payment).where(Payment.invoice_id == order_id).with_for_update())
    ).scalar_one_or_none()
    if payment is None:
        logger.error("tkassa/notify: платёж с OrderId=%r не найден", order_id)
        return PlainTextResponse("OK")  # подтверждаем получение — ретраи не помогут

    # Фискальные реквизиты приходят, когда касса пробила чек, — и приходят
    # ОТДЕЛЬНЫМ уведомлением по уже подтверждённому платежу. Поэтому проверка
    # стоит выше защиты от дублей: иначе отметка о чеке терялась бы, а ночной
    # контроль (app.tasks.check_pending_receipts) ругался бы на каждый
    # нормальный платёж. Отдельного «чек не пробит» Т-Касса не шлёт — провал
    # виден только по тому, что этих полей так и не пришло.
    if any(payload.get(k) for k in ("FiscalDocumentNumber", "FiscalDocumentAttribute",
                                    "ReceiptDatetime", "FnNumber")):
        if payment.receipt_status != "done":
            payment.receipt_status = "done"
            await db.flush()

    # Идемпотентность — только для ПОВТОРНОГО подтверждения оплаты. Возврат
    # приходит по тому же PaymentId уже успешного платежа, и прежняя проверка
    # молча его проглатывала.
    if (payment.status == PaymentStatus.SUCCEEDED
            and payment.provider_transaction_id == payment_id
            and status not in _REFUND_STATUSES):
        await db.commit()
        return PlainTextResponse("OK")
    if payment.status == PaymentStatus.REFUNDED and status in _REFUND_STATUSES:
        await db.commit()
        return PlainTextResponse("OK")  # повтор уведомления о возврате

    target, kind = await _target_for_payment(db, payment, lock=True)
    if target is None:
        return PlainTextResponse("OK")

    if success and status in _SUCCESS_STATUSES:
        payment.provider_transaction_id = payment_id
        payment.status = PaymentStatus.SUCCEEDED
        payment.paid_at = datetime.now(timezone.utc)
        payment.raw_payload = payload

        pan = payload.get("Pan") or ""
        if pan:
            target.card_last4 = pan[-4:]

        if payment.kind == PaymentKind.VERIFICATION:
            rebill_id = payload.get("RebillId")
            if not rebill_id:
                logger.error(
                    "tkassa/notify: верификация без RebillId (OrderId=%s) — "
                    "проверьте, что метод Charge включён поддержкой Т-Кассы", order_id,
                )
                target.auto_renew = False
            else:
                await db.commit()
                pool = await get_arq_pool()
                await pool.enqueue_job(
                    "finalize_tkassa_verification",
                    payment.id, kind, target.id, str(rebill_id), payment.target_amount, payment_id,
                    _job_id=f"tkassa-verify:{payment_id}",
                )
                return PlainTextResponse("OK")
        else:
            now = payment.paid_at
            base = (
                target.subscription_expires_at
                if target.subscription_expires_at and target.subscription_expires_at > now
                else now
            )
            from app.services.subscription import apply_successful_payment
            payment.licensed_from = base
            payment.licensed_until = base + timedelta(days=30 * max(1, payment.months or 1))
            if kind == "business" and payment.order_terms and base <= now:
                target.business_tier = payment.plan
            current_masters = payment.order_terms.get("active_masters") if payment.order_terms else None
            apply_successful_payment(target, payment.licensed_until, active_masters=current_masters)
            target.subscription_status = SalonSubscriptionStatus.ACTIVE
            if kind == "business" and target.hidden_reason == "billing":
                # Оплатили после того, как салон уже скрыли за неоплату
                # (см. app.tasks.expire_unpaid_salons) — возвращаем в каталог.
                target.is_hidden = False
                target.hidden_reason = None

            await _announce_payment(db, payment, target, kind)

        await db.commit()
        return PlainTextResponse("OK")

    if status in _REFUND_STATUSES:
        from app.services.refunds import apply_refund, refunded_share

        payment.provider_transaction_id = payment_id
        # Долю считаем только для частичного возврата: у полного поле Amount
        # в уведомлении несёт сумму платежа, а не «сколько вернули».
        share = 1.0
        if status == "PARTIAL_REFUNDED":
            amount = payload.get("Amount")
            share = refunded_share(
                payment, float(amount) / 100 if amount is not None else None,
            )

        applied = await apply_refund(db, payment, target, kind, share, raw=payload)
        await db.commit()
        logger.info("tkassa/notify: возврат по OrderId=%s (%s): %s",
                    order_id, status, applied or "уже применён")
        return PlainTextResponse("OK")

    if status in _FAILURE_STATUSES or not success:
        payment.status = PaymentStatus.FAILED
        payment.provider_transaction_id = payment_id
        payment.raw_payload = payload

        if payment.kind == PaymentKind.VERIFICATION:
            target.auto_renew = False
        else:
            target.subscription_status = SalonSubscriptionStatus.PAST_DUE
            try:
                from app.services.notifications import notify_admins
                await notify_admins(
                    db, "Не удалось списать оплату подписки",
                    f"{_target_label(target, kind)}: "
                    f"{payload.get('ErrorCode') or 'причина не указана'}",
                )
            except Exception:
                logger.exception("tkassa/notify: не удалось отправить алерт")

        await db.commit()
        return PlainTextResponse("OK")

    # Промежуточный статус (NEW/FORM_SHOWED/3DS_CHECKING и т.п.) — просто
    # подтверждаем получение, ждём терминального уведомления.
    return PlainTextResponse("OK")
