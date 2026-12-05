import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text

from app.core.security import create_access_token, get_password_hash
from app.models.models import (
    AdminAudit, Booking, BookingStatus, Master, ModelMatch, ModelMatchStatus,
    ModelModerationStatus, Review, Salon, SalonMember, SalonModerationStatus,
    SalonPanelMode, SalonRole, SalonSubscriptionStatus, Service, User, UserRole,
)
from tests.test_guest_booking import _WORK, _payload


ARCHIVE = "/api/v1/business/my-salon/archive"


@pytest.fixture
async def stand(db_session):
    async with db_session() as db:
        hashed = get_password_hash("Testpass1")
        owner = User(phone="+79995614301", full_name="Создатель", hashed_password=hashed, role=UserRole.BUSINESS)
        manager = User(phone="+79995614302", full_name="Управляющий", hashed_password=hashed, role=UserRole.BUSINESS)
        model = User(phone="+79995614303", full_name="Модель", hashed_password=hashed, role=UserRole.CLIENT,
                     is_model=True, model_moderation_status=ModelModerationStatus.APPROVED)
        admin = User(phone="+79995614304", full_name="Администратор", hashed_password=hashed, role=UserRole.ADMIN)
        db.add_all([owner, manager, model, admin])
        await db.flush()
        salon = Salon(
            name="Архив тестовый", address="Тестовая", phone="+79995614305", latitude=1, longitude=1,
            creator_id=owner.id, timezone="Europe/Moscow", panel_mode=SalonPanelMode.TEAM,
            moderation_status=SalonModerationStatus.APPROVED, working_hours=_WORK,
            subscription_status=SalonSubscriptionStatus.ACTIVE, guest_booking_enabled=True,
        )
        db.add(salon)
        await db.flush()
        db.add_all([
            SalonMember(salon_id=salon.id, user_id=owner.id, role=SalonRole.OWNER,
                        is_creator=True, permissions={}),
            SalonMember(salon_id=salon.id, user_id=manager.id, role=SalonRole.OWNER,
                        is_creator=False, permissions={"manage_salon": True}),
        ])
        master = Master(user_id=owner.id, salon_id=salon.id, specialization="Парикмахер")
        db.add(master)
        await db.flush()
        service = Service(master_id=master.id, name="Стрижка", price=1000, duration_minutes=30)
        practice = Service(master_id=master.id, name="Практика", price=100, duration_minutes=30,
                           is_model_practice=True, model_seeking_open=True)
        db.add_all([service, practice])
        await db.flush()
        match = ModelMatch(model_user_id=model.id, service_id=practice.id, master_id=master.id,
                           salon_id=salon.id, status=ModelMatchStatus.MATCHED)
        review = Review(salon_id=salon.id, master_id=master.id, client_id=model.id,
                        rating=5, comment="Отзыв сохраняется")
        db.add_all([match, review])
        await db.commit()

    return salon, master, service, owner, manager, model, admin, match, review


def _auth(user):
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def _cookie(client, user):
    client.cookies.set("access_token", create_access_token(user.id))


async def test_archive_closes_old_paths_and_restore_keeps_existing_data(client, db_session, stand):
    salon, master, service, owner, manager, model, admin, match, review = stand
    path = f"{ARCHIVE}?salon_id={salon.id}"
    settings = f"/business/dashboard?salon_id={salon.id}&tab=edit"
    guest_form = f"/book/{salon.id}"
    modern = _payload(salon.id, master.id, service.id, "+79995614306")
    date = datetime.fromisoformat(modern["start_time"])
    params = {"master_id": master.id, "service_id": service.id}
    web_form = "/book"
    old_form = f"/salons/{salon.id}/book"

    first = await client.post("/api/v1/guest/booking", json=modern)
    assert first.status_code == 200, first.text
    first_id, token = first.json()["booking_id"], first.json()["manage_token"]
    # Сохраняем HTML открытых форм до переключения архива.
    assert "guest-book" in (await client.get(guest_form)).text
    _cookie(client, model)
    assert (await client.get(old_form)).status_code == 200
    assert (await client.get(web_form, params=params | {"time": date.isoformat(timespec="minutes")})).status_code == 200
    client.cookies.clear()
    assert salon.name in (await client.get("/salons")).text

    for other in (manager, model, admin):
        for archived in (True, False):
            denied = await client.post(path, headers=_auth(other), json={"archived": archived})
            assert denied.status_code == 403
    _cookie(client, manager)
    assert "salonArchiveBtn" not in (await client.get(settings)).text
    _cookie(client, owner)
    assert "Архивировать салон" in (await client.get(settings)).text
    for _ in range(2):
        archived = await client.post(path, json={"archived": True})
        assert archived.status_code == 200 and archived.json() == {"archived": True}
    archived_settings = (await client.get(settings)).text
    assert "Салон в архиве" in archived_settings and "Восстановить" in archived_settings

    client.cookies.clear()
    assert salon.name not in (await client.get("/salons")).text
    assert "bookingHost" not in (await client.get(f"/salons/{salon.id}")).text
    assert (await client.get(f"/masters/{master.id}")).status_code == 404
    assert f"/salons/{salon.id}</loc>" not in (await client.get("/sitemap.xml")).text
    assert "Запись недоступна" in (await client.get(guest_form)).text
    assert (await client.get(f"/guest-booking/{token}")).status_code == 200

    later = date + timedelta(days=1)
    guest = modern | {"start_time": later.isoformat(), "phone": "+79995614307"}
    assert (await client.post("/api/v1/guest/booking", json=guest)).status_code == 404
    _cookie(client, model)
    assert (await client.get(old_form)).status_code == 404
    assert (await client.get(web_form, params=params | {"time": later.isoformat(timespec="minutes")})).status_code == 404
    queried = await client.get(f"/api/v1/bookings/available/{master.id}", params=params | {"date": later.date().isoformat()})
    assert queried.json()["slots"] == []
    creation = params | {"start_time": later.isoformat(timespec="minutes")}
    assert (await client.post("/api/v1/bookings", json=creation)).status_code == 403
    for route in ("/api/v1/bookings/confirm", "/api/v1/bookings/bookings"):
        assert (await client.post(route, data=creation)).status_code == 403
    accept = await client.post(f"/api/v1/model-matching/matches/{match.id}/accept-slot", json={
        "slot": later.isoformat(),
    })
    assert accept.status_code == 400

    async with db_session() as db:
        assert await db.scalar(select(func.count(Booking.id))) == 1
        assert (await db.get(Booking, first_id)).status == BookingStatus.PENDING
        assert (await db.get(Review, review.id)).comment == "Отзыв сохраняется"
        assert (await db.get(Master, master.id)).is_active
        assert (await db.get(ModelMatch, match.id)).status == ModelMatchStatus.MATCHED
        assert (await db.get(Salon, salon.id)).published_at == salon.published_at

    for _ in range(2):
        restored = await client.post(path, headers=_auth(owner), json={"archived": False})
        assert restored.status_code == 200 and restored.json() == {"archived": False}
    assert salon.name in (await client.get("/salons")).text
    created = await client.post("/api/v1/bookings", json=creation)
    assert created.status_code == 201, created.text
    async with db_session() as db:
        actions = await db.scalars(select(AdminAudit.action).where(AdminAudit.salon_id == salon.id).order_by(AdminAudit.id))
        assert list(actions) == ["archive_salon", "restore_salon_archive"]


async def test_archive_restore_does_not_change_legacy_visibility(client, db_session, stand):
    salon, _, _, owner, *_ = stand
    async with db_session() as db:
        stored = await db.get(Salon, salon.id)
        stored.is_hidden = True
        stored.hidden_reason = "billing"
        stored.panel_mode = SalonPanelMode.SOLO
        await db.commit()
    _cookie(client, owner)
    settings = f"/business/dashboard?salon_id={salon.id}&tab=employees"
    assert "Архивировать профиль" in (await client.get(settings)).text
    path = f"{ARCHIVE}?salon_id={salon.id}"
    assert (await client.post(path, json={"archived": True})).status_code == 200
    assert "Восстановить" in (await client.get(settings)).text
    assert (await client.post(path, json={"archived": False})).status_code == 200
    async with db_session() as db:
        stored = await db.get(Salon, salon.id)
        assert stored.is_hidden and stored.hidden_reason == "billing"
        assert stored.archived_at is None
        stored.is_deleted = True
        stored.is_active = False
        await db.commit()
    assert (await client.post(path, json={"archived": False})).status_code == 409


async def _wait_for_salon_lock(db_session):
    async with db_session() as monitor:
        async with asyncio.timeout(5):
            while True:
                waiting = await monitor.scalar(text("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname = current_database() AND wait_event_type = 'Lock'
                          AND query LIKE 'SELECT salons.id,%')
                """))
                if waiting:
                    return
                await monitor.rollback()
                await asyncio.sleep(0.01)


async def test_in_flight_guest_request_rechecks_archive_after_waiting(client, db_session, stand):
    salon, master, service, *_ = stand
    payload = _payload(salon.id, master.id, service.id, "+79995614308")
    async with db_session() as db:
        locked = await db.scalar(select(Salon).where(Salon.id == salon.id).with_for_update())
        locked.archived_at = datetime.now(timezone.utc)
        async with asyncio.TaskGroup() as tasks:
            guest = tasks.create_task(client.post("/api/v1/guest/booking", json=payload))
            try:
                await _wait_for_salon_lock(db_session)
            finally:
                await db.commit()
    assert guest.result().status_code == 404
    async with db_session() as db:
        assert await db.scalar(select(func.count(Booking.id))) == 0


async def test_archive_waits_for_booking_that_has_started_committing(client, db_session, stand, monkeypatch):
    from app.api.v1.endpoints import guest

    salon, master, service, owner, *_ = stand
    payload = _payload(salon.id, master.id, service.id, "+79995614309")
    ready = asyncio.Event()
    release = asyncio.Event()
    original_commit = guest.commit_booking

    async def pause_before_commit(db, booking):
        ready.set()
        await release.wait()
        await original_commit(db, booking)

    monkeypatch.setattr(guest, "commit_booking", pause_before_commit)
    async with asyncio.TaskGroup() as tasks:
        booking = tasks.create_task(client.post("/api/v1/guest/booking", json=payload))
        await asyncio.wait_for(ready.wait(), timeout=5)
        archive = tasks.create_task(client.post(f"{ARCHIVE}?salon_id={salon.id}", headers=_auth(owner),
                                                json={"archived": True}))
        try:
            await _wait_for_salon_lock(db_session)
        finally:
            release.set()
    assert booking.result().status_code == 200
    assert archive.result().json() == {"archived": True}
    later = payload | {"phone": "+79995614310"}
    assert (await client.post("/api/v1/guest/booking", json=later)).status_code == 404
