from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

from sqlalchemy import select

from app.core.security import create_access_token
from app.models.models import Payment, PaymentKind, PaymentStatus, Salon, SalonSubscriptionStatus, User, UserRole
from app.services.business_renewals import renewal_price
from app.services.tkassa import ChargeResult, InitResult, TKassaError
from app.tasks import _charge_due


async def _salon(db, now, price):
    salon = Salon(name="Тестовая мастерская", address="Томск", city="Томск", latitude=1, longitude=1,
                  phone="+79995551050", email="orders@example.com", timezone="Asia/Tomsk", business_tier="lite",
                  subscription_status=SalonSubscriptionStatus.ACTIVE, subscription_expires_at=now - timedelta(minutes=5),
                  access_until=now + timedelta(hours=3), subscription_amount=price,
                  auto_renew=True, recurring_token="fixture-token")
    db.add(salon)
    await db.flush()
    return salon


async def _operator(db, client, monkeypatch):
    import app.core.config as config_module

    actor = User(phone="+79995551051", role=UserRole.ADMIN, full_name="Оператор тестов", hashed_password="test")
    db.add(actor)
    await db.flush()
    monkeypatch.setattr(config_module.settings, "BUSINESS_ORDER_OPERATOR_ID", actor.id)
    client.cookies.set("access_token", create_access_token(actor.id))


async def test_renewal_uses_verified_old_price_until_notice_takes_effect(client, db_session, monkeypatch):
    now = datetime.now(timezone.utc)
    async with db_session() as db:
        salon = await _salon(db, now, 499.99)
        db.add(Payment(salon_id=salon.id, plan="lite", kind=PaymentKind.VERIFICATION, amount=1.0,
                       target_amount=499.99, provider_transaction_id="verification-test",
                       status=PaymentStatus.REFUNDED))
        await _operator(db, client, monkeypatch)
        await db.commit()
        salon_id = salon.id
    delivered = now - timedelta(days=13)
    effective = delivered + timedelta(days=15)
    notice = {"salon_id": salon_id, "new_amount": "701.35", "order_email": "orders@example.com",
              "reference": "test-notice-1", "delivered_at": delivered.isoformat(),
              "effective_at": effective.isoformat()}
    api = "/api/v1/admin/business/renewal/notice"
    r = await client.post(api, data={**notice, "effective_at": (effective - timedelta(seconds=1)).isoformat()})
    assert "&err=" in r.headers["location"]
    r = await client.post(api, data=notice)
    assert "&ok=" in r.headers["location"]
    fake = AsyncMock()
    fake.init.return_value = InitResult("renewal-test", "https://example.com", "NEW")
    fake.charge.return_value = ChargeResult("renewal-test", "CONFIRMED")
    async with db_session() as db:
        salon = await db.get(Salon, salon_id)
        assert (await renewal_price(db, salon, effective - timedelta(seconds=1)))[0] == Decimal("499.99")
        assert (await renewal_price(db, salon, effective))[0] == Decimal("701.35")
        assert await _charge_due(db, fake, "business", [salon], "", "", now) == 1
        assert fake.init.call_args.kwargs["amount_rub"] == Decimal("499.99")
        renewed = await db.scalar(select(Payment).where(Payment.kind == PaymentKind.RECURRENT))
        assert renewed.order_terms["monthly_rub"] == "499.99"
        assert renewed.licensed_until == salon.access_until == renewed.licensed_from + timedelta(days=30)


async def test_unverified_legacy_price_pauses_only_this_charge(client, db_session, monkeypatch):
    now = datetime.now(timezone.utc)
    notify = AsyncMock()
    monkeypatch.setattr("app.services.notifications.notify_admins", notify)
    async with db_session() as db:
        salon = await _salon(db, now, 565.0)
        db.add(Payment(salon_id=salon.id, plan="lite", kind=PaymentKind.VERIFICATION, amount=1.0,
                       target_amount=499.0, provider_transaction_id="legacy-test", status=PaymentStatus.REFUNDED))
        await _operator(db, client, monkeypatch)
        await db.commit()
        salon_id, last_day = salon.id, salon.access_until
        fake = AsyncMock()
        for _ in range(2):
            assert await _charge_due(db, fake, "business", [salon], "", "", now) == 0
        fake.init.assert_not_awaited()
        notify.assert_awaited_once()
        assert salon.renewal_review_at == now and salon.access_until == last_day and salon.auto_renew
    r = await client.post("/api/v1/admin/business/renewal/confirm", data={
        "salon_id": salon_id, "plan": "lite", "monthly_rub": "499.00", "order_email": "orders@example.com",
        "timezone": "Asia/Tomsk", "reference": "closed-agreement-test-22",
    })
    assert "&ok=" in r.headers["location"]
    async with db_session() as db:
        salon = await db.get(Salon, salon_id)
        assert not salon.renewal_review_at and salon.access_until == last_day
        assert (await renewal_price(db, salon, now))[0] == Decimal("499.00")
        fake.init.return_value = InitResult("pending-test", "https://example.com", "NEW")
        fake.charge.side_effect = TKassaError("Тестовое отсутствие подтверждения")
        monkeypatch.setattr("app.services.notifications.notify_subscription", AsyncMock())
        for _ in range(2):
            assert await _charge_due(db, fake, "business", [salon], "", "", now) == 0
        fake.charge.assert_awaited_once()
        assert salon.access_until == last_day
