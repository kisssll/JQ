import pytest
from sqlalchemy import select

from app.core.security import create_access_token, get_password_hash
from app.models.models import User, UserRole
from app.models.sport import (
    SportCoach,
    SportGymMember,
    SportMembershipPlan,
    SportOrderRequest,
    SportOrganization,
    SportVenue,
)
from app.web.pages.legal import LEGAL_VERSION


async def _auth_user(db_session, client, phone="+79998881122", full_name="Тестовый пользователь"):
    async with db_session() as db:
        user = User(
            phone=phone,
            full_name=full_name,
            hashed_password=get_password_hash("Testpass1"),
            role=UserRole.CLIENT,
            is_active=True,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        user_id = user.id
    token = create_access_token(user_id)
    client.cookies.set("access_token", token)
    return user_id


async def test_register_gym_page_redirects_unauthenticated(client):
    response = await client.get("/sport/business/register-gym")
    assert response.status_code == 302
    assert response.headers["location"] == "/sport/login?redirect=/sport/business/register-gym"

    alias_response = await client.get("/sport/register-gym")
    assert alias_response.status_code == 302
    assert alias_response.headers["location"] == "/sport/login?redirect=/sport/business/register-gym"


async def test_register_gym_page_renders_for_authenticated_user(client, db_session):
    await _auth_user(db_session, client, phone="+79998881122", full_name="Владелец зала")

    response = await client.get("/sport/business/register-gym")
    assert response.status_code == 200
    html = response.text
    assert "Добавить спортивный клуб" in html
    assert 'action="/api/v1/sport/business/apply"' in html
    assert 'name="name"' in html
    assert 'name="description"' in html
    assert 'name="city"' in html
    assert 'name="address"' in html
    assert 'name="phone"' in html
    assert 'name="email"' in html
    assert 'name="offer_accepted"' not in html
    assert 'href="/sport/legal/license"' in html
    assert 'name="pd_consent"' in html
    assert f'value="{LEGAL_VERSION}"' in html


async def test_apply_sport_business_validation_errors(client, db_session):
    phone = "+79998881123"
    await _auth_user(db_session, client, phone=phone, full_name="Тестовый тренер")

    # Для переписки по индивидуальному заказу требуется адрес.
    r1 = await client.post("/api/v1/sport/business/apply", data={
        "name": "Спортклуб Чемпион",
        "city": "Москва",
        "address": "ул. Ленина, 1",
        "phone": phone,
        "offer_accepted": "",
        "pd_consent": "1",
        "consent_version": LEGAL_VERSION,
    })
    assert r1.status_code == 400
    assert "Проверьте адрес электронной почты" in r1.text

    # 2. Missing PD consent
    r2 = await client.post("/api/v1/sport/business/apply", data={
        "name": "Спортклуб Чемпион",
        "city": "Москва",
        "address": "ул. Ленина, 1",
        "phone": phone,
        "offer_accepted": "1",
        "pd_consent": "",
        "consent_version": LEGAL_VERSION,
    })
    assert r2.status_code == 400
    assert "Отметьте согласие на обработку персональных данных" in r2.text

    # 3. Invalid city
    r3 = await client.post("/api/v1/sport/business/apply", data={
        "name": "Спортклуб Чемпион",
        "city": "НесуществующийГород123",
        "address": "ул. Ленина, 1",
        "phone": phone,
        "offer_accepted": "1",
        "pd_consent": "1",
        "consent_version": LEGAL_VERSION,
    })
    assert r3.status_code == 400
    assert "Выберите город из списка" in r3.text

    # 4. Invalid phone
    r4 = await client.post("/api/v1/sport/business/apply", data={
        "name": "Спортклуб Чемпион",
        "city": "Москва",
        "address": "ул. Ленина, 1",
        "phone": "invalid-phone",
        "offer_accepted": "1",
        "pd_consent": "1",
        "consent_version": LEGAL_VERSION,
    })
    assert r4.status_code == 400
    assert "Проверьте номер телефона" in r4.text


async def test_club_opens_only_after_the_confirmed_order(client, db_session, monkeypatch):
    phone = "+79998881124"
    await _auth_user(db_session, client, phone=phone, full_name="Алексей Владелец")

    response = await client.post("/api/v1/sport/business/apply", data={
        "name": "Бойцовский Клуб Руми",
        "city": "Томск",
        "address": "ул. Спортивная, д. 15",
        "phone": phone,
        "email": "club@rumi-sport.ru",
        "description": "Клуб смешанных единоборств и бокса",
        "offer_accepted": "1",
        "pd_consent": "1",
        "consent_version": LEGAL_VERSION,
    })
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/sport/business?submitted=")

    async with db_session() as db:
        user = (await db.execute(select(User).where(User.phone == phone))).scalar_one()
        from datetime import datetime, timedelta, timezone
        from app.services.sport_orders import ConfirmedSportOrder, activate_sport_order
        from app.web.pages.legal import BUSINESS_OFFER_VERSION, PROCESSING_TERMS_VERSION

        assert user.role == UserRole.CLIENT
        inquiry = await db.get(SportOrderRequest, int(location.split("=")[-1]))
        assert inquiry.applicant_id == user.id
        assert inquiry.order is None and inquiry.organization_id is None
        assert (await db.scalars(select(SportOrganization))).first() is None
        admin = User(phone="+79998881903", full_name="Оператор", hashed_password="test",
                     role=UserRole.ADMIN, is_active=True)
        db.add(admin)
        await db.commit()
        from app.core.config import settings
        monkeypatch.setattr(settings, "BUSINESS_ORDER_OPERATOR_ID", admin.id)
        now = datetime.now(timezone.utc)
        order = ConfirmedSportOrder(
            application_id=inquiry.id, representative="Тестовый представитель",
            authority="Тестовый договор", order_email="club@rumi-sport.ru",
            reference="тест-письмо-17", functions=["Кабинет", "Онлайн-запись"],
            key_functions=["Онлайн-запись"], limits="Один клуб",
            price_rub="3000.00", starts_at=now, ends_at=now + timedelta(days=30),
            timezone="Asia/Tomsk", renewal="По отдельному заказу", accepted_at=now,
            offer_version=BUSINESS_OFFER_VERSION, offer_confirmed=True, order_confirmed=True,
            processing="accepted", processing_version=PROCESSING_TERMS_VERSION,
            processing_basis="Подтверждённое поручение по заказу",
        )
        with pytest.raises(ValueError, match="администраторский"):
            await activate_sport_order(db, order, actor_id=user.id)
        form = order.model_dump(mode="json", exclude={"application_id", "organization_id"})
        form.update(offer_confirmed="1", order_confirmed="1", functions="Кабинет\nОнлайн-запись",
                    key_functions="Онлайн-запись")
        action = f"/api/v1/admin/sport/orders/{inquiry.id}/confirm"
        assert (await client.post(action, data=form)).status_code == 403
        client.cookies.set("access_token", create_access_token(admin.id))
        invalid = await client.post(action, data={**form, "processing": ""})
        assert "&err=" in invalid.headers["location"]
        confirmed = await client.post(action, data=form)
        assert "&ok=" in confirmed.headers["location"]
        await db.refresh(inquiry)
        org_id = inquiry.organization_id
        assert await activate_sport_order(db, order, actor_id=admin.id) == org_id
        with pytest.raises(ValueError, match="уже зафиксирован"):
            await activate_sport_order(db, order.model_copy(update={"limits": "Изменено"}), actor_id=admin.id)
        org = await db.get(SportOrganization, org_id)
        assert org.creator_id == user.id
        assert org.moderation_status == "approved" and org.is_published
        assert inquiry.order["terms"]["reference"] == "тест-письмо-17"
        assert inquiry.order["terms"]["price_rub"] == "3000.00"
        assert org.city == "Томск"
        assert org.address == "ул. Спортивная, д. 15"
        assert org.email == "club@rumi-sport.ru"
        # Slug has readable transliteration
        assert org.slug.startswith("boytsovskiy-klub-rumi-")

        # Owner member created
        member = (
            await db.execute(select(SportGymMember).where(SportGymMember.organization_id == org.id))
        ).scalar_one()
        assert member.user_id == user.id
        assert member.role == "owner"
        assert member.is_creator is True
        assert member.is_active is True

        # Main venue created
        venue = (
            await db.execute(select(SportVenue).where(SportVenue.organization_id == org.id))
        ).scalar_one()
        assert venue.name == "Основной зал"
        assert venue.address == "ул. Спортивная, д. 15"

        # Default plans created
        plans = (
            await db.execute(select(SportMembershipPlan).where(SportMembershipPlan.organization_id == org.id))
        ).scalars().all()
        assert len(plans) >= 2
        slug = org.slug

        # Вторая заявка может продлить тот же клуб, сохранив первую редакцию.
        renewal = SportOrderRequest(applicant_id=user.id, application=dict(inquiry.application))
        db.add(renewal)
        await db.flush()
        next_order = order.model_copy(update={
            "application_id": renewal.id, "organization_id": org.id,
            "starts_at": order.ends_at + timedelta(days=1), "ends_at": order.ends_at + timedelta(days=31),
            "reference": "письмо-о-продлении",
        })
        assert await activate_sport_order(db, next_order, actor_id=admin.id) == org.id
        await db.commit()
        assert inquiry.order["terms"]["ends_at"] == order.model_dump(mode="json")["ends_at"]
    client.cookies.set("access_token", create_access_token(user.id))
    assert (await client.get(f"/api/v1/sport/organizations/{slug}")).status_code == 200
    assert (await client.get(f"/api/v1/sport/organizations/{slug}/manage")).status_code == 200


async def test_my_gym_alias_endpoint(client, db_session):
    phone = "+79998881125"
    await _auth_user(db_session, client, phone=phone, full_name="Иван Зал")

    response = await client.post("/api/v1/sport/business/my-gym", data={
        "name": "Фитнес Зал Старт",
        "city": "Новосибирск",
        "address": "Красный проспект, 100",
        "email": "club@example.com",
        "phone": phone,
        "offer_accepted": "1",
        "pd_consent": "1",
        "consent_version": LEGAL_VERSION,
    })
    assert response.status_code == 303
    assert response.headers["location"].startswith("/sport/business?submitted=")


async def test_sport_business_shows_success_only_for_saved_application_of_current_user(client, db_session):
    phone = "+79998881126"
    await _auth_user(db_session, client, phone=phone, full_name="Ольга Спорт")
    notice = "Заявка на подключение клуба принята!"

    for query in ("", "?submitted=999", "?success=1", "?submitted=9999999999"):
        page = await client.get(f"/sport/business{query}")
        assert page.status_code == 200
        assert 'href="/sport/business/register-gym"' in page.text
        assert notice not in page.text

    form = {
        "name": "Клуб Руми", "city": "Томск", "address": "ул. Спортивная, 15",
        "phone": phone, "email": "club@example.com",
        "pd_consent": "1", "consent_version": LEGAL_VERSION,
    }
    rejected = await client.post("/api/v1/sport/business/apply", data={**form, "pd_consent": ""})
    assert rejected.status_code == 400
    assert notice not in rejected.text

    accepted = await client.post("/api/v1/sport/business/apply", data=form)
    assert accepted.status_code == 303
    location = accepted.headers["location"]
    page = await client.get(location)
    assert notice in page.text
    assert page.headers["cache-control"] == "private, no-store"

    client.cookies.clear()
    assert notice not in (await client.get(location)).text
    await _auth_user(db_session, client, phone="+79998881127", full_name="Другой пользователь")
    assert notice not in (await client.get(location)).text
    assert notice not in (await client.get("/sport/business/dashboard?success=1")).text


async def test_sport_business_demo_is_public_and_read_only(client):
    from html.parser import HTMLParser

    class DemoControls(HTMLParser):
        def __init__(self):
            super().__init__()
            self.links = []
            self.controls = []

        def handle_starttag(self, tag, attrs):
            if tag in {"form", "button", "input", "iframe"}:
                self.controls.append(tag)
            if tag == "a":
                self.links.append(dict(attrs).get("href"))

    landing = await client.get("/sport/business")
    assert 'href="/sport/business/demo"' in landing.text
    page = await client.get("/sport/business/demo")
    assert page.status_code == 200
    assert "Доступен только просмотр" in page.text
    markup = DemoControls()
    markup.feed(page.text)
    assert markup.links == ["/sport/business"]
    assert markup.controls == []


async def test_sport_order_period_controls_public_site_and_office(client, db_session):
    from datetime import datetime, timedelta, timezone

    uid = await _auth_user(db_session, client, phone="+79998881904")
    now = datetime.now(timezone.utc)
    async with db_session() as db:
        club = SportOrganization(slug="test-period", name="Заказ", city="Томск", creator_id=uid,
                                 individual_order=True, is_published=True)
        db.add(club)
        await db.flush()
        db.add(SportGymMember(organization_id=club.id, user_id=uid, role="owner",
                              permissions={}, is_creator=True, is_active=True))
        coach = SportCoach(organization_id=club.id, name="Тестовый тренер")
        db.add(coach)
        for start, end in [(now - timedelta(days=20), now - timedelta(days=1)),
                           (now + timedelta(days=2), now + timedelta(days=32))]:
            db.add(SportOrderRequest(applicant_id=uid, application={}, organization_id=club.id,
                                     order={"тест": True}, recorded_at=now, starts_at=start, ends_at=end))
        await db.commit()
        coach_id = coach.id
    assert (await client.get("/api/v1/sport/organizations/test-period")).status_code == 404
    assert (await client.get("/api/v1/sport/organizations/test-period/manage")).status_code == 404
    assert (await client.get("/api/v1/sport/organizations/test-period/account")).status_code == 404
    assert 'test-period' not in (await client.get("/sport/profile")).text
    assert 'sport-gym-ssr' not in (await client.get("/sport/bookings?club=test-period")).text
    assert (await client.get("/sport/test-period")).status_code == 404
    assert (await client.get(f"/api/v1/sport/coaches/{coach_id}/services")).status_code == 404
    assert (await client.get(f"/api/v1/sport/coaches/{coach_id}/available-slots", params={"date": "2026-12-10"})).status_code == 404
    assert "test-period" not in (await client.get("/api/v1/sport/organizations")).text
