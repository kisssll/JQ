"""Возврат денег должен забирать оплаченный период.

Найдено вживую на стейдже: клиент возвращал платёж из приложения банка, а
доступ в нашей системе оставался до прежней даты. Причин было две — статусы
REFUNDED/REVERSED/PARTIAL_REFUNDED не обрабатывались вообще, и защита от
повторных уведомлений глушила их ещё раньше (платёж-то уже SUCCEEDED).
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.models.models import (
    BusinessDowntimeCompensation, Payment, PaymentKind, PaymentStatus, Salon, SalonModerationStatus,
    SalonSubscriptionStatus, User, UserRole,
)
from app.services.subscription import has_access, revoke_paid_period
from app.services.tkassa import _sign


def _target(days_left=30, **kw):
    now = datetime.now(timezone.utc)
    base = dict(
        subscription_expires_at=now + timedelta(days=days_left),
        access_until=now + timedelta(days=days_left),
    )
    base.update(kw)
    return SimpleNamespace(**base)


# ── Правило отката ───────────────────────────────────────────────────────────

def test_full_refund_of_one_month_closes_access():
    target = _target(days_left=30)
    until = revoke_paid_period(target, months=1)
    assert until <= datetime.now(timezone.utc) + timedelta(seconds=1)
    assert not has_access(target)
    assert target.access_until == target.subscription_expires_at


def test_refund_takes_back_exactly_the_paid_term():
    """Предоплата на 3 месяца поверх ещё живого месяца: возврат забирает
    только свои 90 дней, ранее оплаченный срок остаётся."""
    target = _target(days_left=120)
    until = revoke_paid_period(target, months=3)
    left = (until - datetime.now(timezone.utc)).days
    assert 29 <= left <= 30
    assert has_access(target)


def test_partial_refund_takes_back_proportional_share():
    target = _target(days_left=30)
    until = revoke_paid_period(target, months=1, share=0.5)
    left = (until - datetime.now(timezone.utc)).days
    assert 14 <= left <= 15


def test_revocation_may_go_below_now_and_closes_access():
    """Возврат старого платежа, срок которого и так почти истёк: дата уходит в
    прошлое, доступ закрыт. Раньше её поднимали до «сейчас», и при истёкшей
    подписке возврат сдвигал конец периода вперёд (решение 0017, п. 3); текст
    уведомления про прошлую дату больше не говорит — см. apply_refund."""
    target = _target(days_left=1)
    until = revoke_paid_period(target, months=12)
    assert until < datetime.now(timezone.utc)
    assert not has_access(target)


# ── Вебхук ───────────────────────────────────────────────────────────────────

def _signed(payload: dict) -> dict:
    fields = {
        "TerminalKey": str(payload.get("TerminalKey", "")),
        "OrderId": str(payload.get("OrderId", "")),
        "Success": "true" if payload.get("Success") else "false",
        "Status": str(payload.get("Status", "")),
        "PaymentId": str(payload.get("PaymentId", "")),
        "ErrorCode": str(payload.get("ErrorCode", "")),
        "Amount": str(payload.get("Amount", "")),
        "Pan": str(payload.get("Pan", "")),
        "ExpDate": str(payload.get("ExpDate", "")),
    }
    return {**payload, "Token": _sign(fields, settings.TKASSA_PASSWORD)}


@pytest.fixture()
def tkassa_creds(monkeypatch):
    monkeypatch.setattr(settings, "TKASSA_ENABLED", True, raising=False)
    monkeypatch.setattr(settings, "TKASSA_PASSWORD", "test-password", raising=False)
    monkeypatch.setattr(settings, "TKASSA_TERMINAL_KEY", "TEST-TERMINAL", raising=False)
    return settings


_phone_seq = iter(range(1000, 9999))


async def _salon_with_paid_month(db):
    n = next(_phone_seq)
    owner = User(
        phone=f"+7999000{n}", full_name="Владелец",
        hashed_password=get_password_hash("Testpass1"),
        role=UserRole.BUSINESS, is_active=True,
    )
    db.add(owner)
    await db.commit()
    await db.refresh(owner)

    now = datetime.now(timezone.utc)
    salon = Salon(
        name=f"Возвратный-{n}", address="Т", phone="+70000000800",
        latitude=1.0, longitude=1.0, city="Томск", is_active=True,
        creator_id=owner.id,
        moderation_status=SalonModerationStatus.APPROVED,
        business_tier="lite",
        subscription_status=SalonSubscriptionStatus.ACTIVE,
        auto_renew=True, recurring_token="rebill-123",
    )
    db.add(salon)
    await db.commit()
    await db.refresh(salon)
    # листенер conftest грандфазерит access_until одобренным салонам — ставим свой
    salon.subscription_expires_at = now + timedelta(days=30)
    salon.access_until = now + timedelta(days=30)

    payment = Payment(
        salon_id=salon.id, plan="lite", kind=PaymentKind.RECURRENT,
        amount=1250.0, months=1, invoice_id=f"order-refund-{n}",
        provider_transaction_id=f"pay-{n}", status=PaymentStatus.SUCCEEDED,
        paid_at=now,
    )
    db.add(payment)
    await db.commit()
    return salon, payment


async def test_settled_downtime_compensation_is_counted_once_and_preserves_paid_access(client, db_session, monkeypatch):
    import app.core.config as config_module
    from app.models.sport import SportOrderRequest

    now = datetime.now(timezone.utc)
    start, end = now - timedelta(days=5), now + timedelta(days=25)
    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        assert payment.order_terms is None
        payment.order_terms = {"monthly_rub": "1200.00"}
        payment.licensed_from, payment.licensed_until = start, end
        salon.subscription_expires_at = salon.access_until = end
        operator = User(phone="+79995551060", role=UserRole.ADMIN, full_name="Оператор тестов", hashed_password="test")
        sport_order = SportOrderRequest(application={}, order={"terms": {"price_rub": "3000.00"}}, recorded_at=now,
                                       starts_at=start, ends_at=end)
        db.add_all([operator, sport_order])
        await db.commit()
        # Guard-тесты создают новый объект settings, который читает админский маршрут.
        monkeypatch.setattr(config_module.settings, "BUSINESS_ORDER_OPERATOR_ID", operator.id)
        salon_id, payment_id, operator_id, sport_order_id = salon.id, payment.id, operator.id, sport_order.id
    route = "/api/v1/admin/business/downtime-compensations"
    data = {"source_kind": "beauty", "source_id": payment_id, "case_reference": "тест-простой-1",
            "transfer_reference": "тест-банк-1", "period_start": start.isoformat(), "period_end": end.isoformat(),
            "period_price": "1200.00", "outage_seconds": 172800, "amount": "80.00", "settled_at": now.isoformat()}
    assert (await client.post(route, data=data)).status_code == 403
    client.cookies.set("access_token", create_access_token(operator_id))
    wrong_amount = await client.post(route, data={**data, "amount": "81.00"})
    assert wrong_amount.status_code == 302, wrong_amount.text
    assert "&err=" in wrong_amount.headers["location"]
    first = await client.post(route, data=data)
    assert "&ok=" in first.headers["location"]
    assert (await client.post(route, data=data)).headers["location"] == first.headers["location"]
    assert "&err=" in (await client.post(route, data={**data, "transfer_reference": "тест-банк-2"})).headers["location"]
    sport_payment = {**data, "source_kind": "sport", "source_id": sport_order_id,
                     "transfer_reference": "тест-банк-спорт-1", "period_price": "3000.00", "amount": "200.00"}
    assert "&ok=" in (await client.post(route, data=sport_payment)).headers["location"]
    async with db_session() as db:
        salon, payment = await db.get(Salon, salon_id), await db.get(Payment, payment_id)
        assert salon.access_until == salon.subscription_expires_at == end and salon.auto_renew
        assert payment.status == PaymentStatus.SUCCEEDED and payment.amount == 1250.0
        rows = (await db.scalars(select(BusinessDowntimeCompensation).order_by(BusinessDowntimeCompensation.id))).all()
        assert len(rows) == 2 and rows[0].actor_id == operator_id


async def test_webhook_refund_revokes_access(client, db_session, tkassa_creds):
    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, order_id = salon.id, payment.invoice_id
        pay_id = payment.provider_transaction_id

    resp = await client.post("/api/v1/payments/tkassa/notify", json=_signed({
        "TerminalKey": settings.TKASSA_TERMINAL_KEY, "OrderId": order_id,
        "Success": True, "Status": "REFUNDED", "PaymentId": pay_id,
        "Amount": 125000,
    }))
    assert resp.status_code == 200

    async with db_session() as db:
        salon = await db.get(Salon, salon_id)
        payment = (await db.execute(
            select(Payment).where(Payment.invoice_id == order_id)
        )).scalar_one()
        assert payment.status == PaymentStatus.REFUNDED
        assert not has_access(salon)
        assert salon.subscription_status == SalonSubscriptionStatus.CANCELED
        # Деньги вернули — списывать повторно в следующем месяце нельзя
        assert salon.auto_renew is False
        assert salon.recurring_token is None


async def test_webhook_partial_refund_shortens_period(client, db_session, tkassa_creds):
    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, order_id = salon.id, payment.invoice_id
        pay_id = payment.provider_transaction_id

    resp = await client.post("/api/v1/payments/tkassa/notify", json=_signed({
        "TerminalKey": settings.TKASSA_TERMINAL_KEY, "OrderId": order_id,
        "Success": True, "Status": "PARTIAL_REFUNDED", "PaymentId": pay_id,
        "Amount": 62500,  # половина от 1250 ₽
    }))
    assert resp.status_code == 200

    async with db_session() as db:
        salon = await db.get(Salon, salon_id)
        left = (salon.access_until - datetime.now(timezone.utc)).days
        assert 14 <= left <= 15
        assert has_access(salon)          # доступ остаётся, но короче
        assert salon.auto_renew is True   # частичный возврат подписку не рвёт


async def test_repeated_refund_notification_is_idempotent(client, db_session, tkassa_creds):
    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, order_id = salon.id, payment.invoice_id
        pay_id = payment.provider_transaction_id

    body = _signed({
        "TerminalKey": settings.TKASSA_TERMINAL_KEY, "OrderId": order_id,
        "Success": True, "Status": "REFUNDED", "PaymentId": pay_id,
        "Amount": 125000,
    })
    assert (await client.post("/api/v1/payments/tkassa/notify", json=body)).status_code == 200
    async with db_session() as db:
        first = (await db.get(Salon, salon_id)).access_until

    assert (await client.post("/api/v1/payments/tkassa/notify", json=body)).status_code == 200
    async with db_session() as db:
        # Повтор не должен вычитать срок второй раз
        assert (await db.get(Salon, salon_id)).access_until == first


async def test_repeated_confirmation_still_ignored(client, db_session, tkassa_creds):
    """Защиту от дублей мы сузили — проверяем, что она не сломалась."""
    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, order_id = salon.id, payment.invoice_id
        pay_id = payment.provider_transaction_id
        before = salon.access_until

    assert (await client.post("/api/v1/payments/tkassa/notify", json=_signed({
        "TerminalKey": settings.TKASSA_TERMINAL_KEY, "OrderId": order_id,
        "Success": True, "Status": "CONFIRMED", "PaymentId": pay_id,
        "Amount": 125000,
    }))).status_code == 200
    async with db_session() as db:
        assert (await db.get(Salon, salon_id)).access_until == before


def test_refund_does_not_touch_access_granted_outside_payments():
    """Бессрочный доступ (grandfather) и ручная выдача админом живут на
    access_until без subscription_expires_at — возврат их не отбирает."""
    forever = datetime(2099, 1, 1, tzinfo=timezone.utc)
    target = SimpleNamespace(subscription_expires_at=None, access_until=forever)
    assert revoke_paid_period(target, months=1) == forever
    assert target.access_until == forever


# ── Ночная сверка ────────────────────────────────────────────────────────────

class _FakeKassa:
    """Заглушка кассы: отдаёт заранее заданный статус по PaymentId."""

    def __init__(self, states: dict):
        self.states = states
        self.asked: list[str] = []

    async def get_state(self, *, payment_id: str) -> str:
        self.asked.append(payment_id)
        return self.states.get(payment_id, "CONFIRMED")


def _patch_kassa(monkeypatch, states):
    fake = _FakeKassa(states)
    monkeypatch.setattr("app.services.tkassa.TKassaClient", lambda *a, **kw: fake)
    return fake


async def test_reconcile_picks_up_missed_refund(db_session, tkassa_creds, monkeypatch):
    """Уведомление не дошло — сверка должна заметить возврат сама."""
    from app.tasks import reconcile_refunds

    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, pay_id = salon.id, payment.provider_transaction_id

    fake = _patch_kassa(monkeypatch, {pay_id: "REFUNDED"})
    result = await reconcile_refunds({})

    assert pay_id in fake.asked
    assert "refunded:1" in result
    async with db_session() as db:
        salon = await db.get(Salon, salon_id)
        assert not has_access(salon)
        assert salon.auto_renew is False
        payment = (await db.execute(
            select(Payment).where(Payment.provider_transaction_id == pay_id)
        )).scalar_one()
        assert payment.status == PaymentStatus.REFUNDED


async def test_reconcile_leaves_normal_payments_alone(db_session, tkassa_creds, monkeypatch):
    from app.tasks import reconcile_refunds

    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, pay_id = salon.id, payment.provider_transaction_id
        before = salon.access_until

    _patch_kassa(monkeypatch, {pay_id: "CONFIRMED"})
    result = await reconcile_refunds({})

    assert "refunded:0" in result
    async with db_session() as db:
        assert (await db.get(Salon, salon_id)).access_until == before


async def test_reconcile_does_not_apply_refund_twice(db_session, tkassa_creds, monkeypatch):
    """После вебхука платёж уже REFUNDED — сверка не должна вычесть срок ещё раз."""
    from app.tasks import reconcile_refunds

    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, pay_id = salon.id, payment.provider_transaction_id

    _patch_kassa(monkeypatch, {pay_id: "REFUNDED"})
    await reconcile_refunds({})
    async with db_session() as db:
        first = (await db.get(Salon, salon_id)).access_until

    await reconcile_refunds({})
    async with db_session() as db:
        assert (await db.get(Salon, salon_id)).access_until == first


async def test_reconcile_escalates_partial_refund_instead_of_guessing(
    db_session, tkassa_creds, monkeypatch,
):
    """GetState не говорит, сколько вернули — доступ не трогаем, зовём админов."""
    from app.tasks import reconcile_refunds

    async with db_session() as db:
        salon, payment = await _salon_with_paid_month(db)
        salon_id, pay_id = salon.id, payment.provider_transaction_id
        before = salon.access_until

    alerts = []

    async def _capture(db, subject, body=""):
        alerts.append(subject)

    monkeypatch.setattr("app.services.notifications.notify_admins", _capture)
    _patch_kassa(monkeypatch, {pay_id: "PARTIAL_REFUNDED"})
    await reconcile_refunds({})

    assert alerts, "админам должен уйти алерт"
    async with db_session() as db:
        salon = await db.get(Salon, salon_id)
        assert salon.access_until == before  # наугад не списываем
