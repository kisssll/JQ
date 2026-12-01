"""Учёт отдельной выплаты за простой по подтверждённым реквизитам."""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select

from app.models.models import BusinessDowntimeCompensation, Payment, PaymentKind, PaymentStatus
from app.models.sport import SportOrderRequest


class SettledDowntimeCompensation(BaseModel):
    source_kind: Literal["beauty", "sport"]
    source_id: int = Field(gt=0)
    case_reference: str = Field(min_length=1, max_length=255)
    transfer_reference: str = Field(min_length=1, max_length=255)
    period_start: AwareDatetime
    period_end: AwareDatetime
    period_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    outage_seconds: int = Field(ge=24 * 60 * 60)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    settled_at: AwareDatetime


async def record_downtime_compensation(db, data: SettledDowntimeCompensation, actor_id: int) -> int:
    if not data.case_reference.strip() or not data.transfer_reference.strip():
        raise ValueError("Укажите номера карточки происшествия и подтверждённой выплаты.")
    if not data.period_start < data.period_end or not data.period_start <= data.settled_at <= datetime.now(timezone.utc):
        raise ValueError("Проверьте границы оплаченного периода и время перечисления.")
    if data.source_kind == "beauty":
        payment = await db.get(Payment, data.source_id, with_for_update=True)
        if (not payment or not payment.salon_id or payment.status != PaymentStatus.SUCCEEDED
                or payment.kind not in (PaymentKind.MANUAL, PaymentKind.RECURRENT, PaymentKind.SUBSCRIPTION_INITIAL)):
            raise ValueError("Для компенсации нужен исходный подтверждённый платёж бьюти.")
        bounds = (payment.licensed_from, payment.licensed_until)
        terms = payment.order_terms or {}
        price = Decimal(terms["monthly_rub"]) * payment.months if terms.get("monthly_rub") else None
        if price is None and data.period_price > Decimal(str(payment.amount)):
            raise ValueError("Цена периода выше исходного платежа.")
    else:
        order = await db.get(SportOrderRequest, data.source_id, with_for_update=True)
        if not order or not order.recorded_at:
            raise ValueError("Для компенсации нужен подтверждённый спортивный заказ.")
        bounds = (order.starts_at, order.ends_at)
        price = Decimal(order.order["terms"]["price_rub"])
    if bounds[0] and bounds != (data.period_start, data.period_end):
        raise ValueError("Границы периода должны совпадать с сохранённым заказом.")
    if price is not None and price != data.period_price:
        raise ValueError("Укажите согласованную цену оплаченного периода.")

    fields = data.model_dump()
    fields["case_reference"] = data.case_reference.strip()
    fields["transfer_reference"] = data.transfer_reference.strip()
    comp = BusinessDowntimeCompensation
    existing = await db.scalar(select(comp).where(comp.transfer_reference == fields["transfer_reference"]))
    if existing is not None:
        if all(getattr(existing, field) == value for field, value in fields.items()):
            return existing.id
        raise ValueError("Подтверждение этой выплаты уже используется.")

    total = await db.scalar(select(func.sum(comp.amount)).where(
        comp.source_kind == data.source_kind, comp.source_id == data.source_id,
    )) or Decimal("0.00")
    period_seconds = Decimal(str((data.period_end - data.period_start).total_seconds()))
    if data.outage_seconds > period_seconds:
        raise ValueError("Простой выходит за границы оплаченного периода.")
    maximum = (data.period_price * data.outage_seconds / period_seconds).quantize(Decimal("0.01"), ROUND_HALF_UP)
    if total + data.amount != maximum:
        raise ValueError("Сумма должна соответствовать компенсации за суммарный простой за вычетом прежних выплат.")
    record = comp(actor_id=actor_id, **fields)
    db.add(record)
    await db.flush()
    return record.id
