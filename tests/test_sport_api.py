from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from uuid import uuid4
from zoneinfo import ZoneInfo
from zipfile import ZipFile

import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models.models import ConsentDocument, User, UserConsent, UserRole
from app.models.sport import (
    SportBooking,
    SportCoach,
    SportClientMembership,
    SportDiscipline,
    SportGalleryImage,
    SportGymMember,
    SportMembershipPlan,
    SportOrganization,
    SportParticipant,
    SportPayment,
    SportTraining,
    SportVenue,
)
from app.schemas.sport import SportTrainingUpdate
from app.web.pages.legal import LEGAL_VERSION
from tests.conftest import register_user


async def _seed_organization(db_session, booking_date, slug="test-sport-club"):
    weekday = (booking_date.weekday() + 1) % 7
    async with db_session() as db:
        organization = SportOrganization(
            slug=slug,
            name="Тестовый клуб",
            city="Томск",
            description="",
            is_published=True,
        )
        db.add(organization)
        await db.flush()
        db.add(SportVenue(
            organization_id=organization.id,
            name="Тестовый зал",
            address="Тестовый зал",
        ))
        training = SportTraining(
            organization_id=organization.id,
            code="test-session",
            weekdays=[weekday],
            start_time=time(23, 0),
            end_time=time(23, 59),
            coach="Тренер",
            gym="Тестовый зал",
            discipline="Дзю-дзютцу",
            is_active=True,
        )
        db.add(training)
        await db.commit()
        return training.code


def test_sport_training_schedule_requires_positive_duration():
    with pytest.raises(ValidationError):
        SportTrainingUpdate(
            id="invalid-time",
            days=[1],
            time="19:00",
            end="19:00",
            coach="Тренер",
            gym="Зал",
            discipline="Борьба",
            active=True,
        )


def _booking_date():
    today = datetime.now(ZoneInfo(settings.DEFAULT_TIMEZONE)).date()
    return today + timedelta(days=2)


def _booking_payload(default_booking_date, **overrides):
    payload = {
        "name": "Тестовый клиент",
        "phone": "+79990001122",
        "kind": "Пробное",
        "participant": "self",
        "training_id": "test-session",
        "booking_date": default_booking_date.isoformat(),
        "gym": "Тестовый зал",
        "discipline": "Дзю-дзютцу",
        "pd_consent": True,
        "statement_consent": True,
        "consent_version": LEGAL_VERSION,
    }
    payload.update(overrides)
    return payload


async def test_sport_booking_creates_guest_and_records_consent(client, db_session):
    booking_date = _booking_date()
    await _seed_organization(db_session, booking_date)

    response = await client.post(
        "/api/v1/sport/organizations/test-sport-club/bookings",
        json=_booking_payload(booking_date, phone="8 (999) 000-11-22", email="parent@example.com",
                              participant="child", child_name="Участник", child_age=10, experience="Начинающий"),
    )
    assert response.status_code == 201, response.text

    async with db_session() as db:
        booking = await db.get(SportBooking, response.json()["booking_id"])
        user = (
            await db.execute(select(User).where(User.phone == "+79990001122"))
        ).scalar_one()
        consent = (
            await db.execute(
                select(UserConsent).where(
                    UserConsent.phone == "+79990001122",
                    UserConsent.document == ConsentDocument.PD_CONSENT,
                )
            )
        ).scalar_one()

        assert booking.status == "pending"
        assert booking.training_id is not None
        assert booking.client_id == user.id
        assert booking.contact_email == "parent@example.com"
        assert booking.child_name == "Участник"
        assert booking.child_age == 10
        assert booking.requested_date == booking_date
        assert booking.experience == "Начинающий"
        assert user.is_guest is True
        assert consent.version == LEGAL_VERSION
        assert consent.source == "sport_guest_booking"


async def test_sport_booking_rejects_stale_consent_without_creating_user(client, db_session):
    booking_date = _booking_date()
    await _seed_organization(db_session, booking_date)

    response = await client.post(
        "/api/v1/sport/organizations/test-sport-club/bookings",
        json=_booking_payload(booking_date, consent_version="outdated"),
    )
    assert response.status_code == 400
    async with db_session() as db:
        assert (
            await db.execute(select(User).where(User.phone == "+79990001122"))
        ).scalar_one_or_none() is None


async def test_sport_booking_requires_participation_statement_consent(client, db_session):
    booking_date = _booking_date()
    await _seed_organization(db_session, booking_date, slug="sparta")

    response = await client.post(
        "/api/v1/sport/organizations/sparta/bookings",
        json=_booking_payload(booking_date, statement_consent=False),
    )

    assert response.status_code == 400
    assert "Подтвердите согласие на посещение тренировок" in response.text
    async with db_session() as db:
        assert (
            await db.execute(select(User).where(User.phone == "+79990001122"))
        ).scalar_one_or_none() is None


async def test_sparta_booking_saves_the_accepted_agreement_version(client, db_session):
    booking_date = _booking_date()
    await _seed_organization(db_session, booking_date, slug="sparta")
    base = "/api/v1/sport/organizations/sparta"
    catalog = await client.get(f"{base}/catalog")
    agreements = catalog.json()["agreements"]
    payload = _booking_payload(booking_date, statement_consent=True,
                               statement_version=agreements["minor"]["version"])
    assert (await client.post(f"{base}/bookings", json=payload)).status_code == 409

    agreement = agreements["adult"]
    payload["statement_version"] = agreement["version"]
    for fields in ({"kind": "Обычное"}, {"kind": "Обычное", "single_visit": True}):
        assert (await client.post(f"{base}/bookings", json={**payload, **fields})).status_code == 422
    response = await client.post(f"{base}/bookings", json=payload)
    assert response.status_code == 201, response.text
    async with db_session() as db:
        booking = await db.get(SportBooking, response.json()["booking_id"])
        assert booking.training_agreement == {
            **agreement, "audience": "adult", "accepted_at": booking.training_agreement["accepted_at"],
        }
        assert booking.training_agreement["accepted_at"]


async def test_sport_booking_can_request_a_time_before_schedule_is_published(client, db_session):
    await _seed_organization(db_session, _booking_date())
    response = await client.post(
        "/api/v1/sport/organizations/test-sport-club/bookings",
        json=_booking_payload(
            _booking_date(),
            training_id=None,
            booking_date=None,
            gym="Тестовый зал",
        ),
    )
    assert response.status_code == 201, response.text

    async with db_session() as db:
        booking = await db.get(SportBooking, response.json()["booking_id"])
        assert booking.training_id is None
        assert booking.requested_gym == "Тестовый зал"


async def test_sport_catalog_searches_and_filters_gym_cards(client, db_session):
    await _seed_organization(db_session, _booking_date())
    async with db_session() as db:
        db.add(
            SportOrganization(
                slug="other-city-club",
                name="Другой клуб",
                city="Новосибирск",
                description="Фитнес",
                is_published=True,
            )
        )
        await db.commit()

    response = await client.get(
        "/sport/clubs?q=Тестовый&city=Томск&partial=1"
    )
    assert response.status_code == 200
    assert 'class="r-salon gym-card"' in response.text
    assert 'href="/sport/test-sport-club"' in response.text
    assert "Другой клуб" not in response.text

    home = await client.get("/sport")
    assert home.status_code == 200
    assert 'action="/sport/clubs"' in home.text

    page = await client.get("/sport/clubs")
    assert page.status_code == 200
    assert 'id="gymsFilterForm"' in page.text
    assert 'id="gyms-list"' in page.text


async def test_sport_catalog_reads_gym_content_from_database(client, db_session):
    await _seed_organization(db_session, _booking_date())
    async with db_session() as db:
        organization = (
            await db.execute(
                select(SportOrganization).where(SportOrganization.slug == "test-sport-club")
            )
        ).scalar_one()
        db.add_all([
            SportVenue(
                organization_id=organization.id,
                name="Главный зал",
                address="Тестовая, 1",
                description="Большой зал",
            ),
            SportCoach(
                organization_id=organization.id,
                name="Иван Тренер",
                role="Тренер",
                tags="Главный зал",
                experience="5 лет",
                bio="Тренирует группы",
            ),
            SportDiscipline(
                organization_id=organization.id,
                name="Борьба",
                description="Тренировки",
                level="Для всех",
            ),
            SportMembershipPlan(
                organization_id=organization.id,
                code="monthly",
                name="Месяц",
                price=3500,
                unit="в месяц",
                items=["Занятия по расписанию"],
            ),
            SportGalleryImage(
                organization_id=organization.id,
                image_url="/photos/test.jpg",
                alt_text="Тренировка",
            ),
        ])
        await db.commit()

    response = await client.get("/api/v1/sport/organizations/test-sport-club/catalog")
    assert response.status_code == 200, response.text
    data = response.json()
    main_venue = next(venue for venue in data["venues"] if venue["name"] == "Главный зал")
    assert main_venue["address"] == "Тестовая, 1"
    assert data["coaches"][0]["name"] == "Иван Тренер"
    assert data["disciplines"][0]["key"] == "Борьба"
    assert data["plans"][0]["price"] == 3500
    assert data["gallery"][0]["src"] == "/photos/test.jpg"


async def test_sport_business_application_preserves_legacy_access_and_keeps_new_club_pending(
    client, db_session
):
    await _seed_organization(db_session, _booking_date())
    await register_user(client, "+79990001001", full_name="Владелец клуба")
    login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001001", "password": "Testpass1"},
    )
    client.cookies.set("access_token", login.json()["access_token"])

    response = await client.post("/api/v1/sport/business/apply", data={
        "name": "Клуб Томск",
        "city": "Томск",
        "address": "Спортивная, 10",
        "phone": "+79990001001",
        "email": "club@example.com",
        "description": "Клуб для теста",
        "offer_accepted": "1",
        "pd_consent": "1",
        "consent_version": LEGAL_VERSION,
    })
    assert response.status_code == 303, response.text
    assert response.headers["location"].startswith("/sport/business?submitted=")

    from app.models.sport import SportOrderRequest
    async with db_session() as db:
        inquiry = await db.get(SportOrderRequest, int(response.headers["location"].split("=")[-1]))
        assert inquiry.organization_id is None and inquiry.recorded_at is None
        assert (await db.scalars(select(SportGymMember).where(
            SportGymMember.user_id == inquiry.applicant_id
        ))).first() is None
    existing = await client.get("/api/v1/sport/organizations/test-sport-club")
    assert existing.status_code == 200
    catalog = await client.get("/api/v1/sport/organizations")
    assert "Клуб Томск" not in catalog.text


async def test_admin_can_assign_existing_sport_club_to_owner_by_phone(client, db_session):
    from app.core.security import get_password_hash

    await _seed_organization(db_session, _booking_date())
    async with db_session() as db:
        organization = (
            await db.execute(
                select(SportOrganization).where(SportOrganization.slug == "test-sport-club")
            )
        ).scalar_one()
        owner = User(
            phone="+79990001005",
            full_name="Владелец Спарты",
            hashed_password=get_password_hash("Testpass1"),
            role=UserRole.CLIENT,
        )
        new_owner = User(
            phone="+79990001008",
            full_name="Новый владелец",
            hashed_password=get_password_hash("Testpass1"),
            role=UserRole.CLIENT,
        )
        admin = User(
            phone="+79990001006",
            full_name="Старший модератор",
            hashed_password=get_password_hash("Testpass1"),
            role=UserRole.ADMIN,
            is_senior_admin=True,
        )
        db.add_all([owner, new_owner, admin])
        await db.commit()
        organization_id = organization.id

    login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001006", "password": "Testpass1"},
    )
    client.cookies.set("access_token", login.json()["access_token"])
    admin_page = await client.get("/admin?tab=sport")
    assert admin_page.status_code == 200
    assert f"/api/v1/admin/sport/organizations/{organization_id}/owner" in admin_page.text
    response = await client.post(
        f"/api/v1/admin/sport/organizations/{organization_id}/owner",
        data={"owner_phone": "8 (999) 000-10-05"},
    )
    assert response.status_code == 302
    assert "tab=sport" in response.headers["location"]

    async with db_session() as db:
        owner = (
            await db.execute(select(User).where(User.phone == "+79990001005"))
        ).scalar_one()
        organization = await db.get(SportOrganization, organization_id)
        membership = (
            await db.execute(
                select(SportGymMember).where(
                    SportGymMember.organization_id == organization_id,
                    SportGymMember.user_id == owner.id,
                )
            )
        ).scalar_one()
        assert owner.role == UserRole.BUSINESS
        assert organization.creator_id == owner.id
        assert membership.role == "owner"
        assert membership.is_creator and membership.is_active
        old_owner_id = owner.id

    reassigned = await client.post(
        f"/api/v1/admin/sport/organizations/{organization_id}/owner",
        data={"owner_phone": "+79990001008"},
    )
    assert reassigned.status_code == 302
    async with db_session() as db:
        old_membership = (
            await db.execute(
                select(SportGymMember).where(
                    SportGymMember.organization_id == organization_id,
                    SportGymMember.user_id == old_owner_id,
                )
            )
        ).scalar_one()
        assert old_membership.is_active is False
        assert old_membership.is_creator is False

    client.cookies.clear()
    owner_login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001008", "password": "Testpass1"},
    )
    client.cookies.set("access_token", owner_login.json()["access_token"])
    dashboard = await client.get("/sport/business/dashboard")
    assert dashboard.status_code == 303
    assert dashboard.headers["location"] == "/sport/test-sport-club/admin"
    panel = await client.get(dashboard.headers["location"])
    assert panel.status_code == 200
    assert 'data-gym-slug="test-sport-club"' in panel.text


async def test_only_senior_admin_can_assign_sport_club_owner(client, db_session):
    await _seed_organization(db_session, _booking_date())
    await register_user(client, "+79990001007", full_name="Модератор")
    async with db_session() as db:
        moderator = (
            await db.execute(select(User).where(User.phone == "+79990001007"))
        ).scalar_one()
        moderator.role = UserRole.ADMIN
        organization = (
            await db.execute(
                select(SportOrganization).where(SportOrganization.slug == "test-sport-club")
            )
        ).scalar_one()
        await db.commit()
        organization_id = organization.id
    login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001007", "password": "Testpass1"},
    )
    client.cookies.set("access_token", login.json()["access_token"])
    response = await client.post(
        f"/api/v1/admin/sport/organizations/{organization_id}/owner",
        data={"owner_phone": "+79990001005"},
    )
    assert response.status_code == 302
    assert "/login?redirect=/admin" in response.headers["location"]

    async with db_session() as db:
        organization = await db.get(SportOrganization, organization_id)
        assert organization.creator_id is None


async def test_sport_management_includes_bookings_older_than_latest_500(client, db_session):
    await _seed_organization(db_session, _booking_date())
    await register_user(client, "+79990001002", full_name="Владелец")
    login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001002", "password": "Testpass1"},
    )
    client.cookies.set("access_token", login.json()["access_token"])
    async with db_session() as db:
        owner = (await db.execute(select(User).where(User.phone == "+79990001002"))).scalar_one()
        club = (await db.execute(select(SportOrganization).where(
            SportOrganization.slug == "test-sport-club",
        ))).scalar_one()
        db.add(SportGymMember(organization_id=club.id, user_id=owner.id, role="owner", is_creator=True))
        bookings = [
            SportBooking(
                organization_id=club.id, client_id=owner.id, contact_name="Тестовый клиент",
                participant="self", kind="Пробное", requested_gym="", requested_discipline="",
            )
            for _ in range(501)
        ]
        db.add_all(bookings)
        await db.flush()
        expected_ids = [str(booking.id) for booking in reversed(bookings)]
        await db.commit()

    response = await client.get("/api/v1/sport/organizations/test-sport-club/manage")
    assert response.status_code == 200, response.text
    assert [booking["id"] for booking in response.json()["bookings"]] == expected_ids


async def test_sport_management_is_scoped_and_owner_can_add_staff(client, db_session):
    await _seed_organization(db_session, _booking_date())
    await register_user(client, "+79990001002", full_name="Владелец")
    login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001002", "password": "Testpass1"},
    )
    client.cookies.set("access_token", login.json()["access_token"])
    async with db_session() as db:
        owner = (await db.execute(select(User).where(User.phone == "+79990001002"))).scalar_one()
        organization = (
            await db.execute(
                select(SportOrganization).where(SportOrganization.slug == "test-sport-club")
            )
        ).scalar_one()
        db.add(SportGymMember(
            organization_id=organization.id,
            user_id=owner.id,
            role="owner",
            is_creator=True,
        ))
        await db.commit()

    manager = await client.get("/api/v1/sport/organizations/test-sport-club/manage")
    assert manager.status_code == 200, manager.text
    assert manager.json()["role"] == "owner"

    response = await client.post(
        "/api/v1/sport/organizations/test-sport-club/staff",
        data={"phone": "+79990001003", "name": "Администратор", "role": "admin"},
    )
    assert response.status_code == 200, response.text
    credentials = response.json()["credentials"]
    assert credentials["login"] == "+79990001003"
    assert response.headers["Cache-Control"] == "no-store"
    owner_token = client.cookies.get("access_token")
    client.cookies.clear()
    staff_login = await client.post("/api/v1/auth/login-web", data={
        "phone": credentials["login"], "password": credentials["password"],
        "auth_variant": "sport", "redirect": "/sport/test-sport-club/admin",
    }, follow_redirects=False)
    assert staff_login.headers["Location"] == "/sport/test-sport-club/admin"
    staff_panel = await client.get("/api/v1/sport/organizations/test-sport-club/manage")
    assert staff_panel.json()["role"] == "admin"
    client.cookies.clear()
    client.cookies.set("access_token", owner_token)
    async with db_session() as db:
        staff_user = (
            await db.execute(select(User).where(User.phone == "+79990001003"))
        ).scalar_one()
        membership = (
            await db.execute(
                select(SportGymMember).where(SportGymMember.user_id == staff_user.id)
            )
        ).scalar_one()
        assert staff_user.is_guest is True
        assert membership.role == "admin"
        staff_id = membership.id

    removed = await client.delete(
        f"/api/v1/sport/organizations/test-sport-club/staff/admin/{staff_id}"
    )
    assert removed.status_code == 200, removed.text
    readded = await client.post(
        "/api/v1/sport/organizations/test-sport-club/staff",
        data={"phone": "+79990001003", "name": "Администратор", "role": "admin"},
    )
    assert readded.status_code == 200, readded.text
    assert readded.json()["credentials"] is None
    client.cookies.clear()
    await register_user(client, "+79990001003", full_name="Администратор")
    async with db_session() as db:
        staff_user = (
            await db.execute(select(User).where(User.phone == "+79990001003"))
        ).scalar_one()
        membership = (
            await db.execute(
                select(SportGymMember).where(SportGymMember.user_id == staff_user.id)
            )
        ).scalar_one()
        assert staff_user.is_guest is False
        assert membership.is_active is True

    client.cookies.clear()
    await register_user(client, "+79990001004", full_name="Посторонний")
    login = await client.post(
        "/api/v1/auth/login",
        json={"phone": "+79990001004", "password": "Testpass1"},
    )
    client.cookies.set("access_token", login.json()["access_token"])
    denied = await client.get("/api/v1/sport/organizations/test-sport-club/manage")
    assert denied.status_code == 403


async def _sport_owner_panel(client, db_session, slug="test-sport-club"):
    await _seed_organization(db_session, _booking_date(), slug=slug)
    async with db_session() as db:
        organization = await db.scalar(select(SportOrganization).where(SportOrganization.slug == slug))
        owner = User(phone="+79990001800", full_name="Владелец", hashed_password="unused", role=UserRole.CLIENT)
        db.add(owner)
        await db.flush()
        organization.creator_id = owner.id
        db.add(SportGymMember(organization_id=organization.id, user_id=owner.id, role="owner", is_creator=True))
        await db.commit()
    client.cookies.set("access_token", create_access_token(owner.id))
    return f"/api/v1/sport/organizations/{slug}", organization.id


async def test_sparta_account_displays_updated_account_name(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session, slug="sparta")
    response = await client.patch("/api/v1/users/me", json={"full_name": "Иванов Иван"})
    assert response.status_code == 200, response.text
    account = await client.get(f"{base}/account")
    assert account.status_code == 200, account.text
    assert account.json()["profile"]["name"] == "Иванов Иван"


async def test_archived_sport_booking_leaves_working_list(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session)
    booked = await client.post(f"{base}/bookings", json=_booking_payload(_booking_date()))
    assert booked.status_code == 201, booked.text
    booking_id = booked.json()["booking_id"]
    endpoint = f"{base}/bookings/{booking_id}"
    assert (await client.delete(endpoint)).status_code == 200
    assert (await client.delete(endpoint)).status_code == 200
    assert (await client.get(f"{base}/manage/bookings")).json()["bookings"] == []
    archived, = (await client.get(f"{base}/manage/bookings", params={"archived": True})).json()["bookings"]
    assert archived["id"] == str(booking_id)
    assert (await client.post(f"{endpoint}/status", data={"status": "pending"})).status_code == 409


async def test_sparta_owner_manages_public_documents_and_agreements(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session, slug="sparta")
    endpoint = f"{base}/manage/documents"
    pdf = ("charter.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")
    added = await client.post(endpoint, data={"title": "Устав"}, files={"file": pdf})
    assert added.status_code == 200, added.text
    document, = added.json()["documents"]
    assert (await client.get(f"{base}/catalog")).json()["documents"] == [document]

    item = f"{endpoint}/{document['id']}"
    renamed = await client.put(item, data={"title": "Новый устав"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["documents"] == [{**document, "title": "Новый устав"}]
    assert (await client.delete(item)).json()["documents"] == []

    adult = added.json()["agreements"]["adult"]
    changed = await client.put(f"{base}/manage/agreements/adult",
                               data={"title": adult["title"], "text": "Новый текст согласия"})
    assert changed.status_code == 200, changed.text
    agreements = (await client.get(f"{base}/catalog")).json()["agreements"]
    assert agreements["adult"]["version"] != adult["version"]
    assert agreements["minor"] == added.json()["agreements"]["minor"]

    client.cookies.clear()
    assert (await client.post(endpoint, data={"title": "Устав"}, files={"file": pdf})).status_code in (401, 403)


async def test_sport_owner_can_delegate_and_revoke_staff_permissions(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    owner_token = client.cookies.get("access_token")
    added = await client.post(f"{base}/staff", data={
        "phone": "+79990001809", "name": "Администратор", "role": "admin",
    })
    assert added.status_code == 200, added.text
    staff_id = added.json()["member"]["id"]
    async with db_session() as db:
        admin_id = await db.scalar(select(User.id).where(User.phone == "+79990001809"))
        db.add(SportMembershipPlan(organization_id=organization_id, code="base", name="Абонемент", price=2000))
        await db.commit()

    endpoint = f"{base}/manage/staff/{staff_id}/permissions"
    granted = await client.put(endpoint, json={"view_finances": True, "manage_schedule": False, "manage_bookings": False})
    assert granted.status_code == 200, granted.text
    client.cookies.set("access_token", create_access_token(admin_id))
    panel = await client.get(f"{base}/manage")
    assert panel.status_code == 200, panel.text
    assert panel.json()["permissions"]["view_finances"] is True
    assert panel.json()["bookings"] == []
    payment = await client.post(f"{base}/payments", data={"member_name": "Клиент", "plan_code": "base"})
    assert payment.status_code == 200, payment.text
    assert (await client.get(f"{base}/manage/clients")).status_code == 403
    disabled_schedule = await client.put(f"{base}/manage/schedule", json={"trainings": [], "exceptions": {}})
    assert disabled_schedule.status_code == 403
    assert (await client.put(endpoint, json={"manage_schedule": True})).status_code == 403

    client.cookies.set("access_token", owner_token)
    assert (await client.put(endpoint, json={"view_finances": False, "manage_schedule": True})).status_code == 200
    client.cookies.set("access_token", create_access_token(admin_id))
    assert (await client.put(f"{base}/manage/schedule", json={"trainings": [], "exceptions": {}})).status_code == 200
    assert (await client.get(f"{base}/manage")).json()["payments"] == []
    denied_payment = await client.post(f"{base}/payments", data={"member_name": "Клиент", "plan_code": "base"})
    assert denied_payment.status_code == 403


async def test_manage_schedule_saves_new_training_and_date_exception(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session)
    day = _booking_date()
    key = f"{day}:new-training"
    training = {"id": "new-training", "days": [(day.weekday() + 1) % 7], "time": "19:00", "end": "20:00",
                "coach": "Тренер", "gym": "Тестовый зал", "discipline": "Борьба", "active": True}
    saved = await client.put(f"{base}/manage/schedule", json={"trainings": [training], "exceptions": {key: False}})
    assert saved.status_code == 200, saved.text
    result = (await client.get(f"{base}/manage")).json()
    assert result["exceptions"][key] is False
    assert any(item["id"] == "test-session" for item in result["trainings"])
    restored = await client.put(f"{base}/manage/schedule", json={"trainings": [], "exceptions": {key: True}})
    assert restored.status_code == 200, restored.text
    assert key not in (await client.get(f"{base}/manage")).json()["exceptions"]


async def test_venue_gallery_limits_updates_to_one_venue_and_keeps_empty_override(client, db_session, monkeypatch):
    from app.api.v1.endpoints import sport

    base, _ = await _sport_owner_panel(client, db_session, slug="sparta")
    initial = {"name": "Первый зал", "address": "Иркутский тракт, 68"}
    first = (await client.post(f"{base}/manage/venues", json=initial)).json()["id"]
    second = (await client.post(f"{base}/manage/venues", json={"name": "Другой зал", "address": "Фрунзе, 115/3"})).json()["id"]

    async def galleries():
        catalog = await client.get(f"{base}/catalog")
        assert catalog.status_code == 200, catalog.text
        return {int(row["id"]): row for row in catalog.json()["venues"]}

    before = await galleries()
    legacy = before[first]["photos"]
    assert legacy[0] == "/photos/gyms/irk-club-3.jpg"
    photos = [f"/static/photo-{index}.jpg" for index in range(10)]
    endpoint = f"{base}/manage/venues/{first}/photos"
    updated = await client.put(endpoint, json={"expected": legacy, "photos": photos})
    assert updated.status_code == 200, updated.text
    stale = await client.put(endpoint, json={"expected": legacy, "photos": []})
    assert stale.status_code == 409, stale.text

    uploads = []

    async def save_image(photo, folder):
        uploads.append((photo.filename, folder))
        return "/uploads/sport-site/replacement.webp"

    monkeypatch.setattr(sport, "save_image", save_image)
    file = {"photo": ("cover.png", b"example", "image/png")}
    over_limit = await client.post(endpoint, data={"expected": photos}, files=file)
    assert over_limit.status_code == 400, over_limit.text
    assert "10 фотографий" in over_limit.text
    assert uploads == []
    cover = await client.post(endpoint, data={"expected": photos, "replace_index": "0"}, files=file)
    assert cover.status_code == 200, cover.text
    new_photos = cover.json()["photos"]
    assert new_photos == ["/uploads/sport-site/replacement.webp", *photos[1:]]
    assert (await galleries())[first]["photo"] == new_photos[0]
    cleared = await client.put(endpoint, json={"expected": new_photos, "photos": []})
    assert cleared.status_code == 200, cleared.text
    after = await galleries()
    assert after[first]["photos"] == [] and after[first]["photo"] is None
    assert after[second] == before[second]


async def test_trainer_vacation_cancels_existing_booking_and_blocks_new_one(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    day = _booking_date()
    async with db_session() as db:
        coach = SportCoach(organization_id=organization_id, name="Тренер", role="Тренер")
        namesake = SportCoach(organization_id=organization_id, name="Тренер", role="Тренер")
        customer = User(phone="+79990001820", full_name="Ученик", hashed_password="unused", role=UserRole.CLIENT)
        db.add_all([coach, namesake, customer])
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == organization_id))
        training.coach_id = coach.id
        training.coach = coach.name
        other_training = SportTraining(organization_id=organization_id, coach_id=namesake.id, code="namesake-session",
            coach=namesake.name, weekdays=training.weekdays, start_time=training.start_time, end_time=training.end_time,
            gym=training.gym, discipline=training.discipline)
        db.add(other_training)
        await db.flush()
        db.add(SportBooking(organization_id=organization_id, training_id=training.id,
                            client_id=customer.id, contact_name="Ученик", participant="self",
                            kind="Пробное", requested_date=day, requested_gym="Тестовый зал",
                            requested_discipline="Дзю-дзютцу", status="confirmed"))
        db.add_all([
            SportBooking(organization_id=organization_id, coach_id=coach.id, client_id=customer.id,
                contact_name="Индивидуальный ученик", participant="self", kind="individual", requested_date=day + timedelta(days=1),
                requested_gym="Тестовый зал", requested_discipline="Дзю-дзютцу", status="confirmed"),
            SportBooking(organization_id=organization_id, training_id=other_training.id, client_id=customer.id,
                contact_name="Ученик одноимённого тренера", participant="self", kind="Обычное", requested_date=day,
                requested_gym="Тестовый зал", requested_discipline="Дзю-дзютцу", status="confirmed"),
        ])
        await db.commit()
        coach_id = coach.id
    closed = await client.post(f"{base}/closures", json={
        "coach_id": coach_id, "date": day.isoformat(),
        "date_to": (day + timedelta(days=1)).isoformat(), "reason": "Отпуск",
    })
    assert closed.status_code == 200, closed.text
    assert closed.json()["cancelled_bookings"] == 2
    assert {row["name"] for row in closed.json()["to_notify"]} == {"Ученик", "Индивидуальный ученик"}
    exceptions = (await client.get(f"{base}/schedule")).json()["exceptions"]
    assert exceptions[f"{day}:test-session"] is False
    assert f"{day}:namesake-session" not in exceptions
    printed = await client.get(f"{base}/manage/schedule/export", params={
        "start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat(), "format": "print",
    })
    assert printed.status_code == 200, printed.text
    assert "Отменено" in printed.text and "По расписанию" in printed.text
    async with db_session() as db:
        statuses = dict((await db.execute(select(SportBooking.contact_name, SportBooking.status).where(
            SportBooking.organization_id == organization_id,
        ))).all())
        assert statuses == {"Ученик": "cancelled", "Индивидуальный ученик": "cancelled",
                            "Ученик одноимённого тренера": "confirmed"}
    blocked = await client.post(f"{base}/bookings", json=_booking_payload(day))
    assert blocked.status_code == 409


async def test_sport_payment_and_catalog_changes_return_success_after_commit(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        plan = SportMembershipPlan(organization_id=organization_id, code="base", name="Абонемент", price=2000)
        discipline = SportDiscipline(organization_id=organization_id, name="Борьба")
        venue = await db.scalar(select(SportVenue).where(SportVenue.organization_id == organization_id))
        db.add_all([plan, discipline])
        await db.commit()
    payment = await client.post(f"{base}/payments", data={"member_name": "Клиент", "plan_code": "base"})
    assert payment.status_code == 200, payment.text
    assert payment.json()["payment"]["amount"] == 2000
    for path in (f"venues/{venue.id}", f"disciplines/{discipline.id}", f"plans/{plan.id}"):
        deleted = await client.delete(f"{base}/manage/{path}")
        assert deleted.status_code == 200, deleted.text
    closure = await client.post(f"{base}/closures", json={"date": _booking_date().isoformat()})
    assert closure.status_code == 200, closure.text
    deleted_closure = await client.delete(f"{base}/closures/{closure.json()['id']}")
    assert deleted_closure.status_code == 200, deleted_closure.text
    management = (await client.get(f"{base}/manage")).json()
    assert management["venues"] == management["disciplines"] == management["plans"] == []
    assert management["payments"] == [payment.json()["payment"]]
    editor_catalog = await client.get(f"{base}/manage", params={"include_hidden_plans": True})
    assert editor_catalog.status_code == 200
    hidden_plan, = editor_catalog.json()["plans"]
    assert hidden_plan["id"] == plan.id and hidden_plan["is_active"] is False


async def test_manual_sport_clients_appear_before_booking_and_follow_verified_family(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    owner_cookie = client.cookies.get("access_token")
    phone = "+79990001802"
    fields = {"phone": "8 (999) 000-18-02", "name": "Анна Иванова", "kind": "child", "age": 10,
              "representative": "Мария Иванова"}
    created = await client.post(f"{base}/manage/clients", json=fields)
    assert created.status_code == 200, created.text
    anna = created.json()["id"]
    repeat = await client.post(f"{base}/manage/clients", json={**fields, "phone": phone})
    assert repeat.json()["id"] == anna
    other = await client.post(f"{base}/manage/clients", json={**fields, "name": "Борис Иванов", "age": 12})
    boris = other.json()["id"]
    assert boris != anna

    family = await client.get(f"{base}/manage/clients/family", params={"phone": phone})
    assert {row["id"] for row in family.json()["participants"]} == {anna, boris}
    directory = await client.get(f"{base}/manage/clients", params={"search": phone})
    assert directory.status_code == 200, directory.text
    assert {row["participant_id"] for row in directory.json()["clients"]} == {anna, boris}
    assert all(row["booking_status"] is None and not row["active"] for row in directory.json()["clients"])

    async with db_session() as db:
        parent_id = await db.scalar(select(User.id).where(User.phone == phone))
        db.add(SportBooking(organization_id=organization_id, client_id=parent_id, participant="child",
                            contact_name="Мария Иванова", child_name="Анна Иванова", kind="Пробное",
                            requested_gym="", requested_discipline="Борьба", status="pending"))
        await db.commit()
    history = await client.get(f"{base}/manage/bookings", params={"participant_id": anna})
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 1
    assert (await client.get(f"{base}/manage/bookings", params={"participant_id": boris})).json()["total"] == 0
    directory = await client.get(f"{base}/manage/clients", params={"search": phone})
    assert len(directory.json()["clients"]) == 2

    client.cookies.clear()
    account = await register_user(client, phone, full_name="Мария Иванова")
    client.cookies.set("access_token", account["access_token"])
    sports = await client.get(f"{base}/account")
    assert sports.status_code == 200, sports.text
    assert {row["id"] for row in sports.json()["participants"]} == {anna, boris}
    denied = await client.get(f"{base}/manage/clients/family", params={"phone": phone})
    assert denied.status_code == 403
    client.cookies.set("access_token", owner_cookie)

    await _seed_organization(db_session, _booking_date(), slug="second-directory-club")
    async with db_session() as db:
        owner_id = await db.scalar(select(SportOrganization.creator_id).where(SportOrganization.id == organization_id))
        second_id = await db.scalar(select(SportOrganization.id).where(SportOrganization.slug == "second-directory-club"))
        db.add(SportGymMember(organization_id=second_id, user_id=owner_id, role="owner", is_creator=True))
        await db.commit()
    second_base = "/api/v1/sport/organizations/second-directory-club"
    family = await client.get(f"{second_base}/manage/clients/family", params={"phone": phone})
    assert family.json()["participants"] == []
    foreign_history = await client.get(f"{second_base}/manage/bookings", params={"participant_id": anna})
    assert foreign_history.status_code == 404


async def test_sport_client_history_groups_participants_and_preserves_visit_time(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    day = _booking_date() - timedelta(days=10)
    async with db_session() as db:
        parent = User(phone="+79990001801", full_name="Родитель", hashed_password="unused", role=UserRole.CLIENT)
        db.add(parent)
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == organization_id))
        common = dict(organization_id=organization_id, training_id=training.id, client_id=parent.id,
                      contact_name=parent.full_name, kind="Обычное", requested_date=day,
                      requested_gym="Тестовый зал", requested_discipline="Борьба")
        first = SportBooking(**common, participant="child", child_name="Аня", status="pending")
        second = SportBooking(**common, participant="child", child_name="Аня", status="came")
        sibling = SportBooking(**common, participant="child", child_name="Коля", status="came")
        adult = SportBooking(**common, participant="self", status="pending")
        db.add_all([first, second, sibling, adult])
        await db.commit()
    marked = await client.post(f"{base}/bookings/{first.id}/status", data={"status": "came"})
    assert marked.status_code == 200, marked.text
    assert marked.json()["time"] == "23:00"
    async with db_session() as db:
        training = await db.get(SportTraining, training.id)
        training.start_time = time(22, 0)
        await db.commit()

    directory = await client.get(f"{base}/manage/clients", params={"search": "900 01801"})
    assert directory.status_code == 200, directory.text
    assert {row["name"]: row["visits"] for row in directory.json()["clients"]} == {"Аня": 2, "Коля": 1, "Родитель": 0}
    calendar = await client.get(f"{base}/manage/visits/calendar", params={"month": day.isoformat()})
    assert calendar.json() == {"counts": {day.isoformat(): 3}}
    by_day = await client.get(f"{base}/manage/visits", params={"day": day.isoformat()})
    assert {visit["id"] for visit in by_day.json()["visits"]} == {first.id, second.id, sibling.id}
    history = await client.get(f"{base}/manage/visits", params={"client": second.id, "limit": 1})
    assert history.json()["has_more"] is True
    assert history.json()["visits"][0]["id"] == second.id
    next_page = await client.get(f"{base}/manage/visits", params={"client": second.id, "limit": 1, "offset": 1})
    assert next_page.json() == {"has_more": False, "visits": [
        {"id": first.id, "name": "Аня", "date": day.isoformat(), "time": "23:00", "gym": "Тестовый зал",
         "discipline": "Борьба", "coach": "Тренер"},
    ]}
    client.cookies.clear()
    client.cookies.set("access_token", create_access_token(parent.id))
    denied = await client.get(f"{base}/manage/visits", params={"client": second.id})
    assert denied.status_code == 403


async def test_sport_staff_edits_unlinked_coach_and_uploads_photo(client, db_session, monkeypatch, tmp_path):
    base, organization_id = await _sport_owner_panel(client, db_session)
    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    async with db_session() as db:
        coach = SportCoach(organization_id=organization_id, name="Тренер", bio="Старое описание")
        db.add(coach)
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == organization_id))
        training.coach_id = coach.id
        await db.commit()
    photo = BytesIO()
    Image.new("RGB", (20, 20), "blue").save(photo, format="PNG")
    profile = {"name": "Новый тренер", "contact_phone": "8 (999) 000-18-02", "about": "Ведёт детские группы",
               "title": "Старший тренер", "experience": "10 лет", "tags": "Борьба"}
    saved = await client.put(f"{base}/staff/trainer/{coach.id}", data=profile,
                             files={"photo": ("coach.png", photo.getvalue(), "image/png")})
    assert saved.status_code == 200, saved.text
    assert saved.headers["Cache-Control"] == "no-store"
    card = saved.json()["member"]
    assert card["phone"] == "+79990001802"
    assert card["hasAccount"] is True
    credentials = saved.json()["credentials"]
    assert credentials["login"] == "+79990001802"
    owner_token = client.cookies.get("access_token")
    client.cookies.clear()
    staff_login = await client.post("/api/v1/auth/login-web", data={
        "phone": credentials["login"], "password": credentials["password"],
        "auth_variant": "sport", "redirect": "/sport/test-sport-club/admin",
    }, follow_redirects=False)
    assert staff_login.headers["Location"] == "/sport/test-sport-club/admin"
    assert (await client.get(f"{base}/manage")).json()["role"] == "trainer"
    client.cookies.clear()
    client.cookies.set("access_token", owner_token)
    assert card["about"] == profile["about"]
    photo_file = tmp_path / card["photo"].split("/uploads/")[1]
    assert photo_file.is_file()
    manage = (await client.get(f"{base}/manage")).json()
    assert card in manage["team"]
    assert manage["trainings"][0]["coach"] == profile["name"]
    updated = await client.put(f"{base}/staff/trainer/{coach.id}", data={**profile, "remove_photo": "true"})
    assert updated.json()["member"]["photo"] is None
    assert updated.json()["credentials"] is None
    assert not photo_file.exists()


async def test_sport_multiple_owners_support_and_moderator_assignment(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    owner_token = client.cookies.get("access_token")

    # 1. Owner can add another owner (co-owner) via staff endpoint
    add_owner_resp = await client.post(f"{base}/staff", data={
        "phone": "+79990001811", "name": "Второй владелец", "role": "owner",
    })
    assert add_owner_resp.status_code == 200, add_owner_resp.text
    co_owner_data = add_owner_resp.json()["member"]
    assert co_owner_data["role"] == "owner"
    assert co_owner_data["isCreator"] is False
    co_owner_id = co_owner_data["id"]

    # 2. Moderator can add another owner via admin add-owner endpoint
    async with db_session() as db:
        admin = User(
            phone="+79990001899",
            full_name="Модератор платформы",
            hashed_password="unused",
            role=UserRole.ADMIN,
        )
        db.add(admin)
        await db.commit()
    client.cookies.set("access_token", create_access_token(admin.id))

    mod_add_resp = await client.post(
        f"/api/v1/admin/sport/organizations/{organization_id}/add-owner",
        data={"owner_phone": "+79990001822", "owner_name": "Третий владелец"},
    )
    assert mod_add_resp.status_code == 302, mod_add_resp.text
    assert "tab=sport" in mod_add_resp.headers["location"]

    async with db_session() as db:
        third_owner = await db.scalar(select(User).where(User.phone == "+79990001822"))
        assert third_owner is not None
        assert third_owner.role == UserRole.BUSINESS
        third_member = await db.scalar(
            select(SportGymMember).where(
                SportGymMember.organization_id == organization_id,
                SportGymMember.user_id == third_owner.id,
                SportGymMember.is_active.is_(True),
            )
        )
        assert third_member is not None
        assert third_member.role == "owner"
        assert third_member.is_creator is False

    # 3. Moderator can remove an owner
    mod_remove_resp = await client.post(
        f"/api/v1/admin/sport/organizations/{organization_id}/remove-owner",
        data={"user_id": third_owner.id},
    )
    assert mod_remove_resp.status_code == 302
    async with db_session() as db:
        third_member_after = await db.scalar(
            select(SportGymMember).where(
                SportGymMember.organization_id == organization_id,
                SportGymMember.user_id == third_owner.id,
            )
        )
        assert third_member_after.is_active is False

    # 4. Primary owner can remove non-creator co-owner via staff endpoint
    client.cookies.set("access_token", owner_token)
    delete_resp = await client.delete(f"{base}/staff/owner/{co_owner_id}")
    assert delete_resp.status_code == 200, delete_resp.text
    async with db_session() as db:
        co_owner_member = await db.get(SportGymMember, co_owner_id)
        assert co_owner_member.is_active is False

    # 5. /sport/admin redirect test
    sport_admin_resp = await client.get("/sport/admin", follow_redirects=False)
    assert sport_admin_resp.status_code == 302
    assert sport_admin_resp.headers["location"] == "/admin"



async def test_sport_documents_and_gallery_are_configurable_on_another_club(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session)
    document_endpoint = f"{base}/manage/documents"
    pdf = ("charter.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")
    added = await client.post(document_endpoint, data={"title": "Устав", "published": "false"}, files={"file": pdf})
    assert added.status_code == 200, added.text
    assert added.json()["agreements"] == {}
    document, = added.json()["documents"]
    assert (await client.get(f"{base}/catalog")).json()["documents"] == []
    published = await client.put(f"{document_endpoint}/{document['id']}", data={"title": "Устав", "published": "true"})
    assert published.status_code == 200, published.text
    assert (await client.get(f"{base}/catalog")).json()["documents"] == published.json()["documents"]

    gallery_endpoint = f"{base}/manage/gallery"
    first = {"image_url": "/photos/first.jpg", "caption": "Подпись", "alt_text": "Описание фото", "sort_order": 2}
    second = {"image_url": "/photos/second.jpg", "alt_text": "Только описание", "sort_order": 1}
    for image in (first, second):
        result = await client.post(gallery_endpoint, json=image)
        assert result.status_code == 200, result.text
    gallery = (await client.get(f"{base}/catalog")).json()["gallery"]
    assert [(item["src"], item["caption"], item["alt"]) for item in gallery] == [
        (second["image_url"], "", second["alt_text"]),
        (first["image_url"], first["caption"], first["alt_text"]),
    ]


async def test_sport_booking_preserves_selected_club_tariff(client, db_session):
    booking_date = _booking_date()
    await _seed_organization(db_session, booking_date)
    async with db_session() as db:
        organization = await db.scalar(select(SportOrganization))
        db.add(SportMembershipPlan(organization_id=organization.id, code="base", name="Абонемент", price=5000))
        await db.commit()

    endpoint = "/api/v1/sport/organizations/test-sport-club/bookings"
    wrong = await client.post(endpoint, json=_booking_payload(booking_date, plan_code="base"))
    assert wrong.status_code == 400, wrong.text
    accepted = await client.post(endpoint, json=_booking_payload(booking_date, kind="Обычное", plan_code="base"))
    assert accepted.status_code == 201, accepted.text
    async with db_session() as db:
        booking = await db.get(SportBooking, accepted.json()["booking_id"])
        assert booking.selected_plan == {"id": "base", "name": "Абонемент", "price": 5000}
        assert booking.status == "pending"



async def test_sport_payment_due_date_is_opt_in_and_uses_membership_month(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        db.add(SportMembershipPlan(organization_id=organization_id, code="base", name="Абонемент", price=5000, unit="в месяц"))
        await db.commit()

    fields = {"member_name": "Тестовый участник", "plan_code": "base", "month": "2024-02"}
    payment = await client.post(f"{base}/payments", data=fields)
    assert payment.status_code == 200, payment.text
    assert payment.json()["payment"]["dueDate"] is None
    assert payment.json()["payment"]["validUntil"] == "2024-02-29"

    settings_response = await client.put(f"{base}/manage/payment-settings",
                                         json={"method": "club", "due_day": 5, "timezone": "Asia/Tomsk"})
    assert settings_response.status_code == 200, settings_response.text
    result = await client.post(f"{base}/payments", data=fields)
    assert result.status_code == 200, result.text
    overdue = result.json()["payment"]
    assert overdue["dueDate"] == "2024-02-05"
    assert overdue["validUntil"] == "2024-02-29"
    assert overdue["overdue"]
    paid = await client.post(f"{base}/payments/{overdue['id']}/status", data={"status": "paid", "method": "QR"})
    assert paid.status_code == 200, paid.text
    assert paid.json()["payment"]["method"] == "QR"
    assert paid.json()["payment"]["paidAt"] > overdue["dueDate"]
    assert paid.json()["payment"]["overdue"] is False
    assert paid.json()["payment"]["validUntil"] == overdue["validUntil"]


async def test_attendance_setting_is_club_scoped_and_preserves_history(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    await _seed_organization(db_session, _booking_date(), slug="second-club")
    async with db_session() as db:
        owner_id = await db.scalar(select(SportOrganization.creator_id).where(SportOrganization.id == club_id))
        second = await db.scalar(select(SportOrganization.id).where(SportOrganization.slug == "second-club"))
        db.add(SportGymMember(organization_id=second, user_id=owner_id, role="owner", is_creator=True))
        booking = SportBooking(organization_id=club_id, client_id=owner_id, contact_name="Спортсмен",
                               participant="self", kind="Пробное", requested_gym="Зал",
                               requested_discipline="Дзю-дзютцу", requested_date=_booking_date(), status="confirmed")
        db.add(booking)
        await db.flush()
        booking_id = booking.id
        await db.commit()

    saved = await client.post(f"{base}/manage/profile", json={"track_attendance": False})
    assert saved.status_code == 200, saved.text
    assert saved.json()["organization"]["track_attendance"] is False
    other = await client.get("/api/v1/sport/organizations/second-club/manage")
    assert other.status_code == 200, other.text
    assert other.json()["organization"]["track_attendance"] is True

    mark = await client.post(f"{base}/bookings/{booking_id}/status", data={"status": "no_show"})
    assert mark.status_code == 409, mark.text
    for _ in range(2):
        visit = await client.post(f"{base}/bookings/{booking_id}/status", data={"status": "came"})
        assert visit.status_code == 200, visit.text
    history = await client.get(f"{base}/manage/bookings", params={"status": "came"})
    assert history.status_code == 200, history.text
    assert [row["id"] for row in history.json()["bookings"]] == [str(booking_id)]


async def test_non_sparta_club_can_save_panel_tab_order_and_visibility(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session)
    settings = {
        "order": [
            "overview", "panel", "settings", "schedule", "bookings", "payments",
            "promotions", "clients", "visits", "individual", "team", "reports", "reviews",
        ],
        "hidden": ["individual", "reports", "reviews"],
        "trials": "new",
        "payments": "review",
        "clients": "active",
    }

    saved = await client.post(f"{base}/manage/profile", json={"panel_settings": settings})
    assert saved.status_code == 200, saved.text
    assert saved.json()["organization"]["panel_settings"] == settings

    invalid = await client.post(f"{base}/manage/profile", json={
        "panel_settings": {**settings, "hidden": ["panel"]},
    })
    assert invalid.status_code == 422


async def test_panel_menu_permission_is_separate_and_server_scoped(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        organization = await db.get(SportOrganization, organization_id)
        owner_id = organization.creator_id
        organization.panel_settings = {
            "order": ["schedule", "overview", "panel", "payments", "visits", "legacy_owner_tab"],
            "hidden": ["reviews", "payments", "visits", "legacy_visibility"],
            "trials": "all", "payments": "paid", "legacy_filter": "keep",
        }
        admin = User(phone="+79990001821", full_name="Администратор", hashed_password="unused", role=UserRole.CLIENT)
        manager = User(phone="+79990001822", full_name="Управляющий", hashed_password="unused", role=UserRole.CLIENT)
        trainer = User(phone="+79990001823", full_name="Тренер", hashed_password="unused", role=UserRole.CLIENT)
        other_admin = User(phone="+79990001824", full_name="Администратор другого клуба", hashed_password="unused", role=UserRole.CLIENT)
        db.add_all([admin, manager, trainer, other_admin])
        await db.flush()
        other = SportOrganization(slug="panel-menu-other", name="Другой клуб", city="Томск")
        db.add(other)
        await db.flush()
        db.add_all([
            SportGymMember(organization_id=organization_id, user_id=admin.id, role="admin", permissions={}),
            SportGymMember(organization_id=organization_id, user_id=manager.id, role="manager", permissions={}),
            SportGymMember(organization_id=other.id, user_id=other_admin.id, role="admin", permissions={}),
            SportCoach(organization_id=organization_id, user_id=trainer.id, name=trainer.full_name),
        ])
        await db.commit()
        admin_id, manager_id, trainer_id, other_id, other_admin_id = admin.id, manager.id, trainer.id, other.id, other_admin.id

    def sign_in(user_id: int):
        client.cookies.set("access_token", create_access_token(user_id))

    sign_in(admin_id)
    management = await client.get(f"{base}/manage")
    assert management.status_code == 200
    assert management.json()["permissions"]["manage_panel_preferences"] is True
    assert management.json()["permissions"]["edit_site"] is False
    menu = {"order": ["panel", "schedule", "overview", "payments", "visits", "legacy_owner_tab"],
            "hidden": ["reviews", "payments", "visits", "legacy_visibility"]}
    saved = await client.post(f"{base}/manage/panel-menu", json=menu)
    assert saved.status_code == 200, saved.text
    assert saved.json()["menu"] == menu

    mixed_profile = await client.post(f"{base}/manage/profile", json={
        "name": "Подмена", "track_attendance": False,
        "panel_settings": {
            "order": ["panel", "schedule", "overview"], "hidden": ["reviews"],
            "trials": "new", "payments": "review", "clients": "active",
        },
    })
    assert mixed_profile.status_code == 403
    invalid_payload = await client.post(f"{base}/manage/panel-menu", json={**menu, "name": "Подмена"})
    assert invalid_payload.status_code == 422
    fixed_section = await client.post(f"{base}/manage/panel-menu", json={"order": menu["order"], "hidden": ["panel"]})
    assert fixed_section.status_code == 422
    assert (await client.get(f"/api/v1/sport/organizations/panel-menu-other/manage")).status_code == 403
    assert (await client.post("/api/v1/sport/organizations/panel-menu-other/manage/panel-menu", json=menu)).status_code == 403

    async with db_session() as db:
        saved_org = await db.get(SportOrganization, organization_id)
        untouched_org = await db.get(SportOrganization, other_id)
        assert saved_org.name == "Тестовый клуб"
        assert saved_org.track_attendance is True
        assert saved_org.panel_settings == {
            **menu, "trials": "all", "payments": "paid", "legacy_filter": "keep",
        }
        assert untouched_org.panel_settings is None
        manager_member = (await db.execute(select(SportGymMember).where(
            SportGymMember.organization_id == organization_id, SportGymMember.user_id == manager_id,
        ))).scalar_one()
        assert manager_member.permissions == {}

    sign_in(manager_id)
    manager_state = await client.get(f"{base}/manage")
    assert manager_state.status_code == 200
    assert manager_state.json()["permissions"]["manage_panel_preferences"] is False
    assert manager_state.json()["permissions"]["edit_site"] is False
    assert (await client.post(f"{base}/manage/panel-menu", json=menu)).status_code == 403
    async with db_session() as db:
        manager_member = (await db.execute(select(SportGymMember).where(
            SportGymMember.organization_id == organization_id, SportGymMember.user_id == manager_id,
        ))).scalar_one()
        manager_member.permissions = {"manage_panel_preferences": True}
        await db.commit()
    granted_state = await client.get(f"{base}/manage")
    assert granted_state.json()["permissions"]["manage_panel_preferences"] is True
    manager_menu = {"order": ["schedule", "panel"], "hidden": ["reviews"]}
    granted_save = await client.post(f"{base}/manage/panel-menu", json=manager_menu)
    assert granted_save.status_code == 200, granted_save.text
    assert granted_save.json()["menu"] == manager_menu

    sign_in(trainer_id)
    trainer_state = await client.get(f"{base}/manage")
    assert trainer_state.status_code == 200
    assert trainer_state.json()["permissions"]["manage_panel_preferences"] is False
    assert (await client.post(f"{base}/manage/panel-menu", json=menu)).status_code == 403

    sign_in(other_admin_id)
    other_management = await client.get("/api/v1/sport/organizations/panel-menu-other/manage")
    assert other_management.status_code == 200
    assert other_management.json()["permissions"]["manage_panel_preferences"] is True
    assert other_management.json()["permissions"]["edit_site"] is False
    other_menu = {"order": ["overview", "panel"], "hidden": ["reviews"]}
    other_saved = await client.post("/api/v1/sport/organizations/panel-menu-other/manage/panel-menu", json=other_menu)
    assert other_saved.status_code == 200, other_saved.text
    assert other_saved.json()["menu"] == other_menu
    async with db_session() as db:
        other_org = await db.get(SportOrganization, other_id)
        assert other_org.panel_settings == other_menu  # NULL stays free of synthesized defaults.
        other_org.panel_settings = {}
        await db.commit()
    empty_saved = await client.post("/api/v1/sport/organizations/panel-menu-other/manage/panel-menu", json=other_menu)
    assert empty_saved.status_code == 200, empty_saved.text
    async with db_session() as db:
        other_org = await db.get(SportOrganization, other_id)
        assert other_org.panel_settings == other_menu  # {} also gains only the two menu fields.
        other_org.panel_settings = {
            "trials": "unscheduled", "payments": "all", "clients": "active", "legacy_extra": "preserve",
        }
        await db.commit()
    preserved_menu = {"order": ["schedule", "overview", "panel"], "hidden": ["reviews"]}
    active_saved = await client.post("/api/v1/sport/organizations/panel-menu-other/manage/panel-menu", json=preserved_menu)
    assert active_saved.status_code == 200, active_saved.text
    async with db_session() as db:
        other_org = await db.get(SportOrganization, other_id)
        assert other_org.panel_settings == {
            **preserved_menu, "trials": "unscheduled", "payments": "all", "clients": "active",
            "legacy_extra": "preserve",
        }

    sign_in(owner_id)
    owner_save = await client.post(f"{base}/manage/profile", json={
        "track_attendance": False,
        "panel_settings": {
            "order": ["panel", "schedule", "overview"], "hidden": ["reviews"],
            "trials": "new", "payments": "review", "clients": "active",
        },
    })
    assert owner_save.status_code == 200, owner_save.text
    assert owner_save.json()["organization"]["track_attendance"] is False
    assert owner_save.json()["organization"]["panel_settings"]["payments"] == "review"
    async with db_session() as db:
        primary = await db.get(SportOrganization, organization_id)
        secondary = await db.get(SportOrganization, other_id)
        assert primary.panel_settings["payments"] == "review"
        assert secondary.panel_settings == {
            **preserved_menu, "trials": "unscheduled", "payments": "all", "clients": "active",
            "legacy_extra": "preserve",
        }


async def test_sport_booking_search_and_assignment_include_early_pending_requests(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        owner_id = await db.scalar(select(SportOrganization.creator_id).where(SportOrganization.id == organization_id))
        early = SportBooking(
            organization_id=organization_id, client_id=owner_id, contact_name="Ранняя заявка",
            participant="self", kind="Обычное", requested_gym="Тестовый зал",
            requested_discipline="Дзю-дзютцу", status="pending",
        )
        db.add(early)
        await db.flush()
        early_id = early.id
        db.add_all([
            SportBooking(
                organization_id=organization_id, client_id=owner_id, contact_name=f"Участник {i}",
                participant="self", kind="Обычное", requested_gym="Тестовый зал",
                requested_discipline="Дзю-дзютцу", status="confirmed",
            )
            for i in range(501)
        ])
        await db.commit()

    management = await client.get(f"{base}/manage")
    assert management.status_code == 200, management.text
    assert management.json()["bookingCounts"] == {"new": 1, "needsTime": 1}
    assert management.json()["newTrialCount"] == 0
    assert any(item["id"] == str(early_id) for item in management.json()["bookings"])
    result = await client.get(f"{base}/manage/bookings", params={"query": "Ранняя", "needs_time": "true"})
    assert result.status_code == 200, result.text
    assert result.json()["total"] == 1
    assert result.json()["bookings"][0]["id"] == str(early_id)

    trials = await client.get(f"{base}/manage/bookings", params={"kind": "trial", "status": "new"})
    assert trials.status_code == 200, trials.text
    assert trials.json()["total"] == 0
    history = await client.get(f"{base}/manage/bookings", params={"kind": "all", "status": "all", "page": 17})
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 502
    assert str(early_id) in {item["id"] for item in history.json()["bookings"]}
    workbook = await client.get(f"{base}/manage/bookings", params={"format": "xlsx", "page": 17})
    assert workbook.status_code == 200
    with ZipFile(BytesIO(workbook.content)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert sheet.count("<row>") == 503
    printable = await client.get(f"{base}/manage/bookings", params={"format": "print", "query": "Ранняя"})
    assert printable.status_code == 200 and "<thead>" in printable.text and "Строк: 1" in printable.text

    scheduled = await client.put(f"{base}/bookings/{early_id}/training", data={
        "training_id": "test-session", "booking_date": _booking_date().isoformat(),
    })
    assert scheduled.status_code == 200, scheduled.text
    result = await client.get(f"{base}/manage/bookings", params={"query": "Ранняя"})
    booking, = result.json()["bookings"]
    assert booking["status"] == "new"
    assert booking["sessionId"] == "test-session"
    assert booking["time"] == "23:00"


async def test_sport_membership_and_rename_keep_two_children_separate(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    owner_cookie = client.cookies.get("access_token")
    async with db_session() as db:
        db.add(SportMembershipPlan(organization_id=organization_id, code="base", name="Абонемент", price=5000, unit="в месяц"))
        await db.commit()
    for name, age in (("Аня", 10), ("Борис", 12)):
        result = await client.post(f"{base}/bookings", json=_booking_payload(_booking_date(), participant="child", child_name=name, child_age=age))
        assert result.status_code == 201, result.text
    async with db_session() as db:
        parent_id = await db.scalar(select(User.id).where(User.phone == "+79990001122"))

    client.cookies.set("access_token", create_access_token(parent_id))
    account = (await client.get(f"{base}/account")).json()
    ids = {row["name"]: row["id"] for row in account["participants"]}
    assert len(ids) == 2
    renamed = await client.post(f"{base}/bookings", json=_booking_payload(
        _booking_date(), participant="child", participant_id=ids["Аня"], child_name="Анна", child_age=10,
    ))
    assert renamed.status_code == 201, renamed.text

    client.cookies.set("access_token", owner_cookie)
    member = await client.post(f"{base}/payments", data={
        "member_name": "Анна", "participant_id": ids["Аня"], "plan_code": "base", "month": "2024-02",
    })
    assert member.status_code == 200, member.text
    payment = member.json()["payment"]
    assert payment["membershipId"]
    client.cookies.set("access_token", create_access_token(parent_id))
    account = (await client.get(f"{base}/account")).json()
    assert {row["name"]: row["id"] for row in account["participants"]} == {"Анна": ids["Аня"], "Борис": ids["Борис"]}
    assert [item["participantId"] for item in account["bookings"]].count(ids["Аня"]) == 2
    membership, = account["memberships"]
    assert membership["participantId"] == ids["Аня"]
    assert membership["endsOn"] == "2024-02-29"
    assert membership["payment"]["status"] == "pending"

    client.cookies.set("access_token", owner_cookie)
    async with db_session() as db:
        attended = await db.get(SportBooking, renamed.json()["booking_id"])
        attended.requested_date = datetime.now(ZoneInfo(settings.DEFAULT_TIMEZONE)).date()
        await db.commit()
    arrived = await client.post(f"{base}/bookings/{renamed.json()['booking_id']}/status", data={"status": "came"})
    assert arrived.status_code == 200, arrived.text
    paid = await client.post(f"{base}/payments/{payment['id']}/status", data={"status": "paid", "method": "QR"})
    assert paid.status_code == 200, paid.text
    paid_at = paid.json()["payment"]["paidAt"]
    report = await client.get(f"{base}/manage/reports/payments", params={"start": paid_at, "end": paid_at})
    assert report.status_code == 200, report.text
    assert report.json()["summary"]["received"] == 5000
    assert report.json()["summary"]["paidForMonth"] == 0
    exported = await client.get(f"{base}/manage/reports/payments", params={"start": paid_at, "end": paid_at, "format": "csv"})
    assert exported.status_code == 200, exported.text
    assert "Анна" in exported.text and "5000" in exported.text
    trial = await client.get(f"{base}/manage/reports/trials", params={"start": paid_at, "end": paid_at})
    assert trial.status_code == 200, trial.text
    assert (trial.json()["signed"], trial.json()["visited"], trial.json()["converted"]) == (2, 1, 1)
    attendance = await client.get(f"{base}/manage/reports/attendance", params={"start": paid_at, "end": paid_at})
    assert attendance.status_code == 200, attendance.text
    assert attendance.json()["summary"]["came"] == 1
    memberships = await client.get(f"{base}/manage/reports/memberships", params={"start": "2024-02-01", "end": "2024-02-29"})
    assert memberships.status_code == 200, memberships.text
    assert memberships.json()["summary"]["active"] == 1


async def test_sport_booking_replay_notifies_assigned_coach_once(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        trainer = User(phone="+79990004004", full_name="Тренер", hashed_password="unused", role=UserRole.CLIENT)
        db.add(trainer)
        await db.flush()
        coach = SportCoach(organization_id=organization_id, user_id=trainer.id, name="Тренер")
        db.add(coach)
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == organization_id))
        training.coach_id = coach.id
        await db.commit()
        trainer_id = trainer.id

    payload = _booking_payload(_booking_date(), request_key="309cf88e-fa30-4258-a171-0cc5b82c1a5a")
    first = await client.post(f"{base}/bookings", json=payload)
    replay = await client.post(f"{base}/bookings", json=payload)
    assert first.status_code == replay.status_code == 201, (first.text, replay.text)
    assert first.json()["booking_id"] == replay.json()["booking_id"]
    booking = first.json()["booking_id"]
    for status in ("confirmed", "confirmed", "cancelled", "cancelled"):
        changed = await client.post(f"{base}/bookings/{booking}/status", data={"status": status})
        assert changed.status_code == 200, changed.text

    client.cookies.set("access_token", create_access_token(trainer_id))
    feed = await client.get(f"{base}/manage/coach-notifications")
    assert feed.status_code == 200, feed.text
    events = feed.json()
    assert [item["text"].split(" · ")[0] for item in events] == ["Запись отменена", "Запись подтверждена", "Новая заявка"]
    assert all("training=test-session" in item["path"] and "23:00" in item["text"] for item in events)
    forbidden = await client.post(f"{base}/bookings/{booking}/status", data={"status": "no_show"})
    assert forbidden.status_code == 409, forbidden.text


@pytest.mark.parametrize(("day", "overdue"), [(1, False), (5, False), (6, True)])
async def test_sport_payment_deadline_uses_inclusive_local_day(client, db_session, monkeypatch, day, overdue):
    from app.api.v1.endpoints import sport

    class LocalClock(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = datetime(2026, 12, day, 0, 1, tzinfo=ZoneInfo("Asia/Tomsk"))
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

    base, organization_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        club = await db.get(SportOrganization, organization_id)
        club.payment_settings = {"method": "club", "due_day": 5, "timezone": "Asia/Tomsk"}
        db.add(SportMembershipPlan(organization_id=organization_id, code="base", name="Абонемент", price=5000, monthly=True))
        await db.commit()
    monkeypatch.setattr(sport, "datetime", LocalClock)
    response = await client.post(f"{base}/payments", data={"member_name": "Тестовый участник", "plan_code": "base"})
    assert response.status_code == 200, response.text
    payment = response.json()["payment"]
    assert payment["dueDate"] == "2026-12-05"
    assert payment["validUntil"] == "2026-12-31"
    assert payment["overdue"] is overdue


async def test_sport_payroll_counts_group_once_and_keeps_the_coach_who_led_it(client, db_session):
    base, organization_id = await _sport_owner_panel(client, db_session)
    session_date = _booking_date() - timedelta(days=3)
    async with db_session() as db:
        organization = await db.get(SportOrganization, organization_id)
        first, replacement = [SportCoach(organization_id=organization_id, name=name)
                              for name in ("Первый тренер", "Новый тренер")]
        db.add_all([first, replacement])
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == organization_id))
        training.coach_id = replacement.id
        db.add_all([
            SportBooking(
                organization_id=organization_id, client_id=organization.creator_id,
                training_id=training.id, attendance_coach_id=first.id, contact_name=f"Клиент {i}",
                participant="self", kind="Обычное", requested_date=session_date,
                requested_gym=training.gym, requested_discipline=training.discipline,
                status=status, price=price,
            )
            for i, (status, price) in enumerate((("came", 100), ("came", 200), ("no_show", 600), ("cancelled", 900)))
        ])
        await db.commit()
        first_id, replacement_id = first.id, replacement.id

    setup = await client.post(f"{base}/coaches/{first_id}/payroll", json={
        "commission_percent": 50, "base_rate_per_session": 500, "bonus": 0, "notes": "",
    })
    assert setup.status_code == 200, setup.text
    params = {"start": session_date.isoformat(), "end": session_date.isoformat()}
    result = await client.get(f"{base}/coaches/{first_id}/payroll/summary", params=params)
    assert result.status_code == 200, result.text
    payroll = result.json()
    assert payroll["total_sessions"] == 1
    assert payroll["total_revenue"] == 300
    assert payroll["total_payout"] == 650
    assert len(payroll["sessions"][0]["booking_ids"]) == 2
    other = await client.get(f"{base}/coaches/{replacement_id}/payroll/summary", params=params)
    assert other.status_code == 200, other.text
    assert other.json()["total_sessions"] == 0


@pytest.mark.parametrize(("day", "amount", "due"), [
    (1, "3000.00", "2026-12-05"),
    (5, "3000.00", "2026-12-05"),
    (10, "3000.00", None),
    (11, "2032.26", None),
])
def test_sport_membership_quote_uses_independent_deadline_and_daily_proration(day, amount, due):
    from datetime import date
    from app.services.sport_membership_pricing import membership_quote

    quote = membership_quote(3000, date(2026, 12, 1), date(2026, 12, day), {
        "due_day": 5, "proration_start_day": 11, "proration_method": "daily",
    })
    assert quote.payload()["amount"] == amount
    assert quote.payload()["dueDate"] == due
    assert quote.payload()["endsOn"] == "2026-12-31"


async def test_sparta_owner_can_save_custom_proration(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session, slug="sparta")
    endpoint = f"{base}/manage/payment-settings"
    default = (await client.get(endpoint)).json()
    assert default["proration_start_day"] == 11
    assert default["include_next_month"] is True

    saved = await client.put(endpoint, json={
        "custom_proration": True, "proration_method": "daily",
        "proration_start_day": 17, "include_next_month": False,
    })
    assert saved.status_code == 200, saved.text
    result = (await client.get(endpoint)).json()
    assert result["custom_proration"] is True
    assert result["proration_start_day"] == 17
    assert result["include_next_month"] is False
    preview = await client.post(f"{endpoint}/preview", json={
        "month": "2026-04-01", "price": 3000, "custom_proration": True,
        "proration_method": "daily", "proration_start_day": 17,
    })
    assert preview.status_code == 200, preview.text
    rows = preview.json()["rows"]
    assert rows[15]["amount"] == "3000.00"
    assert rows[16]["amount"] == "1400.00"


def test_sport_membership_weekly_bands_end_at_short_month_boundary():
    from datetime import date
    from pydantic import ValidationError
    from app.schemas.sport import SportPaymentSettings
    from app.services.sport_membership_pricing import membership_quote

    config = SportPaymentSettings(proration_method="weekly", proration_bands=[
        {"start": 11, "end": 20, "numerator": 2, "denominator": 3},
        {"start": 21, "end": 31, "numerator": 1, "denominator": 3},
    ]).model_dump()
    for year, day in ((2024, 29), (2026, 28)):
        quote = membership_quote(3000, date(year, 2, 1), date(year, 2, day), config)
        assert quote.ends_on.day == day
        assert quote.payload()["amount"] == "1000.00"
    assert membership_quote(3000, date(2027, 1, 1), date(2027, 1, 1), config).payload()["amount"] == "3000.00"
    with pytest.raises(ValidationError):
        SportPaymentSettings(proration_method="weekly", proration_bands=config["proration_bands"][:1])


async def test_public_booking_and_buy_links_and_anonymous_gift_order(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="gift-route-club")
    async with db_session() as db:
        db.add(SportMembershipPlan(organization_id=club_id, code="gift-test", name="Подарочный сертификат", price=1500, monthly=False))
        db.add(SportMembershipPlan(organization_id=club_id, code="single-test", name="Разовый абонемент", price=5000, monthly=False))
        await db.commit()
    for path in ("book", "book?sessionId=training-1&date=2029-12-15", "buy", "buy?tariff=gift-test"):
        page = await client.get(f"/sport/gift-route-club/{path}")
        assert page.status_code == 200
        assert 'data-gym-slug="gift-route-club"' in page.text

    body = {"plan_code": "gift-test", "request_key": str(uuid4()), "buyer_name": "Покупатель",
            "buyer_phone": "+79993334455", "giver_name": "Даритель", "recipient_name": "Получатель",
            "anonymous": True, "pd_consent": True}
    created = await client.post(f"{base}/account/gifts", json=body)
    assert created.status_code == 200, created.text
    payment = created.json()["payment"]
    assert payment["amount"] == 1500
    assert created.json()["gift"] == {"recipient": "Получатель", "giver": None, "anonymous": True}
    repeated = await client.post(f"{base}/account/gifts", json=body)
    assert repeated.json()["payment"]["id"] == payment["id"]
    reopened = await client.get(f"{base}/account/gifts/{payment['id']}")
    assert reopened.json()["gift"]["giver"] is None
    reviewed = await client.post(f"{base}/account/gifts/{payment['id']}/review")
    assert reviewed.status_code == 200
    assert reviewed.json()["payment"]["reviewRequestedAt"]
    assert (await client.post(f"{base}/account/gifts/{payment['id']}/review")).status_code == 200
    journal = await client.get(f"{base}/manage/payment-journal?status=review")
    assert journal.status_code == 200, journal.text
    gift_entry = next(item for item in journal.json()["payments"] if item["id"] == payment["id"])
    assert gift_entry["buyerName"] == "Покупатель"
    assert gift_entry["buyerPhone"] == "+79993334455"
    assert gift_entry["planType"] == "gift"
    confirmed = await client.post(f"{base}/payments/{payment['id']}/status", data={"status": "paid", "method": "qr"})
    assert confirmed.status_code == 200, confirmed.text
    assert (await client.get(f"{base}/account/gifts/{payment['id']}")).json()["gift"]["giver"] is None
    named = await client.post(f"{base}/account/gifts", json={**body, "request_key": str(uuid4()), "anonymous": False})
    assert named.status_code == 200 and named.json()["gift"]["giver"] == "Даритель"
    person = await client.post(f"{base}/account/participants", json={"kind": "self", "name": "Покупатель"})
    quote = (await client.get(f"{base}/membership-quote/single-test")).json()
    assert quote["amount"] == "5000.00" and quote["endsOn"] is None
    bought = await client.post(f"{base}/account/memberships", json={
        "participant_id": person.json()["id"], "plan_code": "single-test", "expected": quote,
    })
    assert bought.status_code == 200, bought.text
    assert bought.json()["payment"]["amount"] == 5000
    async with db_session() as db:
        assert await db.scalar(select(SportBooking.id).where(SportBooking.organization_id == club_id)) is None


async def test_customer_checkout_freezes_payment_and_review_is_idempotent(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        plan = SportMembershipPlan(organization_id=club_id, code="monthly-checkout", name="Абонемент", price=3000, monthly=True)
        db.add(plan)
        await db.commit()
        plan_id = plan.id
    first = await client.post(f"{base}/account/participants", json={"kind": "child", "name": "Анна", "age": 10})
    second = await client.post(f"{base}/account/participants", json={"kind": "child", "name": "Иван", "age": 12})
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    quote = (await client.get(f"{base}/membership-quote/monthly-checkout")).json()
    assert quote["amount"] == "3000.00"
    participant_id = first.json()["id"]
    body = {"participant_id": participant_id, "plan_code": "monthly-checkout", "expected": quote}
    rejected = await client.post(f"{base}/account/memberships", json={**body, "expected": {**quote, "amount": "1.00"}})
    assert rejected.status_code == 409
    created = await client.post(f"{base}/account/memberships", json=body)
    assert created.status_code == 200, created.text
    payment = created.json()["payment"]
    async with db_session() as db:
        plan = await db.get(SportMembershipPlan, plan_id)
        plan.price = 4500
        await db.commit()
    replay = await client.post(f"{base}/account/memberships", json=body)
    assert replay.json()["payment"]["amount"] == payment["amount"] == 3000
    reviewed = await client.post(f"{base}/account/payments/{payment['id']}/review")
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["payment"]["reviewRequestedAt"]
    again = await client.post(f"{base}/account/payments/{payment['id']}/review")
    assert again.json() == reviewed.json()
    paid = await client.post(f"{base}/payments/{payment['id']}/status", data={"status": "paid", "method": "QR"})
    assert paid.status_code == 200, paid.text
    account = (await client.get(f"{base}/account")).json()
    membership, = account["memberships"]
    assert membership["participantId"] == participant_id
    assert membership["payment"]["status"] == "paid"
    active = await client.get(f"{base}/manage/active-members")
    assert active.status_code == 200, active.text
    assert [item["id"] for item in active.json()["members"]] == [participant_id]


async def test_membership_report_and_active_members_use_the_same_paid_date_rule(client, db_session, monkeypatch):
    from app.api.v1.endpoints import sport

    class ClubClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2029, 12, 14, 19, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(sport, "datetime", ClubClock)
    base, club_id = await _sport_owner_panel(client, db_session)
    check_date = date(2029, 12, 15)
    first = date(2029, 12, 1)
    last = date(2029, 12, 31)
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        club.payment_settings = {"timezone": "Asia/Tomsk"}
        gym_id = await db.scalar(select(SportTraining.id).where(SportTraining.organization_id == club_id))

        def participant(name):
            item = SportParticipant(organization_id=club_id, user_id=club.creator_id,
                                    identity_key=name, name=name, kind="child", age=12)
            db.add(item)
            return item

        primary = participant("Первый")
        awaiting = participant("Ожидает")
        other = participant("Исключён")
        fillers = [participant(f"Участник {index:02d}") for index in range(30)]
        await db.flush()

        def membership(person, title, starts, ends, *, gym=None):
            item = SportClientMembership(participant_id=person.id, plan_name=title,
                                         starts_on=starts, ends_on=ends, training_id=gym)
            db.add(item)
            return item

        starting = membership(primary, "Первый день", check_date, last, gym=gym_id)
        ending = membership(primary, "Последний день", first, check_date, gym=gym_id)
        pending = membership(awaiting, "Ожидает оплаты", first, last, gym=gym_id)
        unregistered = membership(other, "Без записи об оплате", first, last, gym=gym_id)
        future = membership(other, "Будущий", check_date + timedelta(days=1), last)
        expired = membership(other, "Истёкший", first, check_date - timedelta(days=1))
        open_ended = membership(other, "Без даты окончания", first, None)
        filler_memberships = [membership(person, "Групповой", first, last) for person in fillers]
        await db.flush()

        def payment(item, person, status):
            row = SportPayment(organization_id=club_id, client_id=club.creator_id, membership_id=item.id,
                               member_name=person.name, plan_name=item.plan_name, amount=1000,
                               payment_date=first, month="2029-12", status=status)
            db.add(row)
            return row

        payment(starting, primary, "paid")
        payment(ending, primary, "paid")
        pending_payment = payment(pending, awaiting, "pending")
        for item in (future, expired, open_ended):
            payment(item, other, "paid")
        for item, person in zip(filler_memberships, fillers):
            payment(item, person, "paid")
        await db.flush()
        boundary_ids = {starting.id, ending.id}
        pending_id, payment_id, unregistered_id = pending.id, pending_payment.id, unregistered.id
        primary_id, awaiting_id = primary.id, awaiting.id
        await db.commit()

    async def report(status="active", **params):
        response = await client.get(f"{base}/manage/reports/memberships", params={
            "start": first.isoformat(), "end": check_date.isoformat(), "status": status, **params,
        })
        assert response.status_code == 200, response.text
        return response.json()

    async def members(**params):
        response = await client.get(f"{base}/manage/active-members", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    first_page = await report()
    second_page = await report(page=2)
    assert first_page["asOf"] == second_page["asOf"] == check_date.isoformat()
    assert first_page["total"] == second_page["total"] == first_page["summary"]["active"] == 32
    assert len(first_page["memberships"]) == 30 and len(second_page["memberships"]) == 2
    active_ids = [item["id"] for page in (first_page, second_page) for item in page["memberships"]]
    assert len(set(active_ids)) == 32 and boundary_ids <= set(active_ids)
    assert set(item["id"] for item in (await report(gym="Тестовый зал"))["memberships"]) == boundary_ids
    waiting = await report("pending", gym="Тестовый зал")
    assert waiting["total"] == waiting["summary"]["pending"] == 1
    assert [(item["id"], item["paymentStatus"]) for item in waiting["memberships"]] == [(pending_id, "pending")]
    missing = await report("unregistered")
    assert missing["total"] == missing["summary"]["unregistered"] == 1
    assert [(item["id"], item["paymentStatus"]) for item in missing["memberships"]] == [(unregistered_id, None)]

    member_first = await members()
    member_second = await members(page=2, as_of=check_date.isoformat())
    assert member_first["asOf"] == member_second["asOf"] == check_date.isoformat()
    assert member_first["total"] == member_second["total"] == 31
    assert member_first["has_more"] and not member_second["has_more"]
    member_ids = [item["id"] for page in (member_first, member_second) for item in page["members"]]
    assert len(member_first["members"]) == 30 and len(member_second["members"]) == 1
    assert len(set(member_ids)) == len(member_ids) == 31
    assert primary_id in member_ids and awaiting_id not in member_ids

    paid = await client.post(f"{base}/payments/{payment_id}/status", data={"status": "paid", "method": "QR"})
    assert paid.status_code == 200, paid.text
    assert (await report("pending"))["total"] == 0
    assert (await report())["total"] == 33
    assert pending_id in {item["id"] for item in (await report(gym="Тестовый зал"))["memberships"]}
    paid_members = await members()
    assert paid_members["total"] == 32
    assert awaiting_id in {item["id"] for item in paid_members["members"]}


async def test_overdue_membership_invoice_can_be_reviewed_or_requoted_in_place(client, db_session, monkeypatch):
    from app.api.v1.endpoints import sport

    class ClubClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2029, 12, 16, 5, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(sport, "datetime", ClubClock)
    base, club_id = await _sport_owner_panel(client, db_session)
    first = (await client.post(f"{base}/account/participants", json={"kind": "child", "name": "Анна", "age": 10})).json()
    second = (await client.post(f"{base}/account/participants", json={"kind": "child", "name": "Иван", "age": 12})).json()
    async with db_session() as db:
        plan = SportMembershipPlan(organization_id=club_id, code="late-monthly", name="Абонемент", price=3500, monthly=True)
        db.add(plan)
        await db.flush()
        memberships = [
            SportClientMembership(participant_id=person_id, plan_id=plan.id, plan_name=plan.name,
                                  starts_on=starts, ends_on=ends)
            for person_id, starts, ends in (
                (first["id"], date(2029, 12, 1), date(2029, 12, 31)),
                (second["id"], date(2029, 12, 1), date(2029, 12, 31)),
                (first["id"], date(2030, 1, 1), date(2030, 1, 31)),
                (first["id"], date(2029, 12, 1), None),
            )
        ]
        db.add_all(memberships)
        await db.flush()
        payments = [
            SportPayment(organization_id=club_id, membership_id=item.id, plan_id=plan.id,
                         member_name=name, plan_name=plan.name, amount=3000,
                         payment_date=date(2029, 12, 1), month=item.starts_on.strftime("%Y-%m"),
                         due_date=date(2029, 12, 15), valid_until=item.ends_on, status=status)
            for item, name, status in zip(memberships, ("Анна", "Иван", "Анна", "Анна"), ("pending", "pending", "paid", "paid"))
        ]
        db.add_all(payments)
        await db.flush()
        late, refresh, future, undated = [item.id for item in payments]
        stranger = User(phone="+79990001899", full_name="Другой клиент", hashed_password="unused", role=UserRole.CLIENT)
        db.add(stranger)
        await db.flush()
        stranger_id = stranger.id
        await db.commit()

    quote_url = f"{base}/membership-quote/late-monthly"
    params = {"participant_id": second["id"], "billing_period": "current", "refresh_payment_id": refresh}
    assert (await client.get(quote_url, params={**params, "participant_id": first["id"]})).status_code == 404
    before = (await client.get(f"{base}/account")).json()
    by_id = {int(item["payment"]["id"]): item for item in before["memberships"]}
    assert by_id[future]["membershipStatus"] == "upcoming"
    assert by_id[undated]["membershipStatus"] == "undated"
    assert by_id[late]["membershipStatus"] == "inactive" and by_id[late]["payment"]["overdue"]
    review_url = f"{base}/account/payments/{late}/review"
    owner_cookie = client.cookies.get("access_token")
    client.cookies.set("access_token", create_access_token(stranger_id))
    assert (await client.post(review_url)).status_code == 404
    assert (await client.get(quote_url, params=params)).status_code == 404
    client.cookies.set("access_token", owner_cookie)
    review = await client.post(review_url)
    assert review.status_code == 200 and review.json()["payment"]["reviewRequestedAt"]
    assert (await client.post(review_url)).json() == review.json()
    reloaded = (await client.get(f"{base}/account")).json()
    assert next(item["payment"] for item in reloaded["memberships"] if item["payment"]["id"] == str(late)) == review.json()["payment"]
    assert (await client.get(quote_url, params={**params, "participant_id": first["id"], "refresh_payment_id": late})).status_code == 409
    confirmed = await client.post(f"{base}/payments/{late}/status", data={"status": "paid", "method": "QR", "paid_on": "2029-12-15"})
    assert confirmed.status_code == 200 and confirmed.json()["payment"]["paidAt"] == "2029-12-15"

    quoted = await client.get(quote_url, params=params)
    assert quoted.status_code == 200, quoted.text
    assert quoted.json()["amount"] == "3500.00" and "paymentId" not in quoted.json()
    updated = await client.post(f"{base}/account/memberships", json={
        **params, "plan_code": "late-monthly", "expected": quoted.json(),
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["payment"]["id"] == str(refresh)
    assert updated.json()["payment"]["name"] == "Иван" and not updated.json()["payment"]["overdue"]
    after = (await client.get(f"{base}/account")).json()
    assert len(after["memberships"]) == 4
    assert next(item for item in after["memberships"] if item["payment"]["id"] == str(late))["membershipStatus"] == "active"


async def test_sparta_combined_payment_is_one_receipt_with_monthly_allocations(client, db_session, monkeypatch):
    from datetime import date, timezone
    from app.api.v1.endpoints import sport
    from app.models.sport import SportClientMembership, SportPayment

    class DecemberClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2029, 12, 15, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(sport, "datetime", DecemberClock)
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        plan = SportMembershipPlan(organization_id=club_id, code="year-end", name="Абонемент", price=3000, monthly=True,
                                   checkout_settings={"assignment": False, "variants": [], "coaches": [], "venues": []})
        db.add(plan)
        await db.commit()
        plan_id = plan.id

    async def participant(name):
        response = await client.post(f"{base}/account/participants", json={"kind": "child", "name": name, "age": 10})
        assert response.status_code == 200, response.text
        return response.json()["id"]

    async def quote(person_id):
        return await client.get(f"{base}/membership-quote/year-end", params={"participant_id": person_id})

    first = await participant("Анна")
    preview = (await quote(first)).json()
    assert preview["amount"] == "4645.16"
    assert preview["endsOn"] == "2030-01-31"
    december, january = preview["parts"]
    assert december["basePrice"] == january["basePrice"] == "3000.00"
    settings_preview = await client.post(f"{base}/manage/payment-settings/preview", json={
        "month": "2029-12-01", "price": 3000, "proration_method": "daily", "due_day": 5,
    })
    assert settings_preview.status_code == 200, settings_preview.text
    preview_day = settings_preview.json()["rows"][14]
    assert preview_day["amount"] == preview["amount"]
    assert preview_day["parts"] == preview["parts"]
    assert (december["amount"], december["days"], december["monthDays"]) == ("1645.16", 17, 31)
    assert (january["amount"], january["kind"], january["startsOn"]) == ("3000.00", "full", "2030-01-01")
    body = {"participant_id": first, "plan_code": "year-end", "expected": preview}
    created = await client.post(f"{base}/account/memberships", json=body)
    assert created.status_code == 200, created.text
    payment = created.json()["payment"]
    assert payment["amount"] == 4645.16 and payment["parts"] == preview["parts"]
    reviewed = await client.post(f"{base}/account/payments/{payment['id']}/review")
    assert reviewed.status_code == 200
    queue = (await client.get(f"{base}/manage/payment-journal", params={"status": "review"})).json()
    assert queue["total"] == 1 and queue["payments"][0]["parts"] == preview["parts"]
    assert queue["payments"][0]["planType"] == "monthly"
    confirmed = await client.post(f"{base}/payments/{payment['id']}/status",
                                  data={"status": "paid", "method": "QR", "paid_on": "2029-12-14"})
    assert confirmed.status_code == 200, confirmed.text
    journal = (await client.get(f"{base}/manage/payment-journal", params={"month": "2029-12-01", "status": "paid"})).json()
    entry, = journal["payments"]
    assert (entry["name"], entry["planType"], entry["amount"], entry["paidAt"], entry["validUntil"], entry["method"]) == (
        "Анна", "monthly", 4645.16, "2029-12-14", "2030-01-31", "QR")
    assert (await quote(first)).status_code == 409
    for start, end, received, membership in (
        ("2029-12-01", "2029-12-31", 4645.16, 1645.16), ("2030-01-01", "2030-01-31", 0, 3000),
    ):
        params = {"start": start, "end": end}
        report = (await client.get(f"{base}/manage/reports/payments", params=params)).json()
        assert report["summary"]["received"] == received
        assert report["summary"]["paidForMonth"] == membership
        assert len(report["payments"]) == bool(received)
        memberships = (await client.get(f"{base}/manage/reports/memberships", params=params)).json()
        assert memberships["paidByMonth"] == [{"month": start[:7], "amount": membership}]
    export = await client.get(f"{base}/manage/reports/payments", params={
        "start": "2029-12-14", "end": "2029-12-14", "format": "csv",
    })
    assert len(export.text.splitlines()) == 2 and "4645.16" in export.text

    for paid_month, expected_month, expected_amount in (
        ("2029-12", "2030-01", "3000.00"), ("2030-01", "2029-12", "1645.16"),
    ):
        child = await participant(f"Участник {paid_month}")
        first_day = date.fromisoformat(f"{paid_month}-01")
        async with db_session() as db:
            existing = SportClientMembership(participant_id=child, plan_id=plan_id, plan_name="Абонемент",
                                            starts_on=first_day, ends_on=first_day.replace(day=31))
            db.add(existing)
            await db.flush()
            db.add(SportPayment(organization_id=club_id, membership_id=existing.id, plan_id=plan_id,
                                member_name="Участник", plan_name="Абонемент", amount=3000, status="paid",
                                payment_date=first_day, month=paid_month, valid_until=existing.ends_on))
            await db.commit()
        remainder = (await quote(child)).json()
        assert remainder["amount"] == expected_amount
        assert [part["month"] for part in remainder["parts"]] == [expected_month]
        created = await client.post(f"{base}/account/memberships", json={**body, "participant_id": child, "expected": remainder})
        assert created.status_code == 200, created.text
        assert created.json()["payment"]["parts"] == remainder["parts"]


def test_sport_checkout_bundle_uses_weekly_bands_and_club_opt_in():
    from datetime import date
    from app.services.sport_membership_pricing import membership_checkout_parts

    config = {"due_day": 5, "proration_start_day": 11, "proration_method": "weekly", "proration_bands": [
        {"start": 11, "end": 17, "numerator": 2, "denominator": 3},
        {"start": 18, "end": 31, "numerator": 1, "denominator": 3},
    ]}
    for day in (1, 5, 10):
        early = membership_checkout_parts(3000, date(2030, 2, day), {**config, "include_next_month": True})
        assert list(early) == ["2030-02"]
        assert early["2030-02"]["amount"] == "3000.00"
        assert early["2030-02"]["dueDate"] == ("2030-02-05" if day <= 5 else None)
    day = date(2030, 2, 18)
    assert list(membership_checkout_parts(3000, day, config)) == ["2030-02"]
    enabled = membership_checkout_parts(3000, day, {**config, "include_next_month": True})
    february, march = enabled.values()
    assert (february["amount"], february["numerator"], february["denominator"]) == ("1000.00", 1, 3)
    assert (february["bandStart"], february["bandEnd"]) == ("2030-02-18", "2030-02-28")
    assert (march["amount"], march["endsOn"]) == ("3000.00", "2030-03-31")


async def test_coach_dated_window_is_scoped_to_service_and_becomes_unavailable(client, db_session):
    from app.models.sport import SportService

    base, club_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        coach = SportCoach(organization_id=club_id, user_id=club.creator_id, name="Тренер")
        db.add(coach)
        await db.flush()
        service = SportService(organization_id=club_id, coach_id=coach.id, name="Индивидуально", price=1500, duration_minutes=60)
        other = SportService(organization_id=club_id, coach_id=coach.id, name="Другая услуга", price=1500, duration_minutes=60)
        db.add_all([service, other])
        await db.flush()
        coach_id, service_id, other_id = coach.id, service.id, other.id
        await db.commit()
    created = await client.post(f"{base}/manage/plans", json={
        "code": "personal-window", "booking_kind": "individual", "name": "Персональный тариф",
        "price": 1700, "service_ids": [service_id],
    })
    assert created.status_code == 200, created.text
    day = _booking_date().isoformat()
    data = {"day": day, "start_time": "10:00", "end_time": "11:00", "service_id": service_id}
    added = await client.post(f"{base}/manage/individual-windows", json=data)
    assert added.status_code == 201, added.text
    window = added.json()["id"]
    overlap = await client.post(f"{base}/manage/individual-windows", json=data)
    assert overlap.status_code == 409, overlap.text
    slots = f"/api/v1/sport/coaches/{coach_id}/available-slots"
    params = {"date": day, "service_id": service_id}
    assert (await client.get(slots, params=params)).json()["slots"] == ["10:00"]
    payload = {"coach_id": coach_id, "service_id": service_id, "plan_code": "personal-window",
               "start_time": f"{day}T10:00:00", "name": "Первый клиент", "phone": "+79990007711"}
    wrong = await client.post(f"{base}/book-coach", json={**payload, "service_id": other_id})
    assert wrong.status_code == 400, wrong.text
    booked = await client.post(f"{base}/book-coach", json=payload)
    assert booked.status_code == 201, booked.text
    journal = await client.get(f"{base}/manage/bookings", params={"query": "Первый клиент"})
    assert journal.status_code == 200 and any(item["name"] == "Первый клиент" for item in journal.json()["bookings"])
    assert booked.json()["price"] == 1700
    assert (await client.get(slots, params=params)).json()["slots"] == []
    busy = await client.post(f"{base}/book-coach", json={**payload, "phone": "+79990007712"})
    assert busy.status_code == 409, busy.text
    assert (await client.delete(f"{base}/manage/individual-windows/{window}")).status_code == 409


async def test_named_coach_window_booking(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        coach = SportCoach(organization_id=club_id, user_id=club.creator_id, name="Тренер")
        db.add(coach)
        await db.flush()
        coach_id = coach.id
        await db.commit()
    day = _booking_date().isoformat()
    response = await client.post(f"{base}/manage/individual-windows", json={
        "day": day, "start_time": "10:00", "end_time": "11:00", "name": "Грэпплинг"})
    assert response.status_code == 201, response.text
    window_id = response.json()["id"]
    renamed = await client.patch(f"{base}/manage/individual-windows/{window_id}", json={"name": "Индивидуальный грэпплинг"})
    assert renamed.status_code == 200, renamed.text
    services = (await client.get(f"/api/v1/sport/coaches/{coach_id}/services")).json()
    service = next(item for item in services if item["name"] == "Индивидуальный грэпплинг")
    slots = f"/api/v1/sport/coaches/{coach_id}/available-slots"
    params = {"date": day, "service_id": service["id"]}
    assert (await client.get(slots, params=params)).json()["slots"] == ["10:00"]
    payload = {"coach_id": coach_id, "service_id": service["id"], "start_time": f"{day}T10:00:00",
               "name": "Первый клиент", "phone": "+79990007711"}
    booked = await client.post(f"{base}/book-coach", json=payload)
    assert booked.status_code == 201, booked.text
    assert (await client.get(slots, params=params)).json()["slots"] == []
    assert (await client.post(f"{base}/book-coach", json={**payload, "phone": "+79990007712"})).status_code == 409
    windows = (await client.get(f"{base}/manage/individual-windows")).json()["windows"]
    assert any(item["service"] == "Индивидуальный грэпплинг" for item in windows)


async def test_sparta_cabinet_keeps_guest_booking_and_schedule_context_after_registration(client, db_session):
    from urllib.parse import parse_qs, urlsplit

    booking_date = _booking_date()
    await _seed_organization(db_session, booking_date, slug="sparta")
    base = "/api/v1/sport/organizations/sparta"
    agreement = (await client.get(f"{base}/catalog")).json()["agreements"]["minor"]
    guest = await client.post(f"{base}/bookings", json=_booking_payload(
        booking_date, participant="child", child_name="Анна Иванова", child_age=10, statement_version=agreement["version"],
    ))
    assert guest.status_code == 201, guest.text
    booking_id = str(guest.json()["booking_id"])
    old = await client.get(f"/sport/bookings?club=sparta&from=schedule&coach=Тренер&booking={booking_id}", follow_redirects=False)
    target = old.headers["location"]
    assert target.startswith("/sport/sparta/account?")
    assert parse_qs(urlsplit(target).query) == {"from": ["schedule"], "coach": ["Тренер"], "booking": [booking_id]}
    gate = await client.get(target, follow_redirects=False)
    login = gate.headers["location"]
    assert parse_qs(urlsplit(login).query)["redirect"] == [target]
    assert "/sport/forgot-password?redirect=" in (await client.get(login)).text

    phone = "+79990001122"
    otp = (await client.post("/api/v1/auth/register/send-code", json={"phone": phone})).json()
    registered = await client.post("/api/v1/auth/register-web", data={
        "phone": phone, "password": "Testpass1", "full_name": "Тестовый Родитель", "request_id": otp["request_id"],
        "code": otp["dev_code"], "pd_consent": "1", "consent_version": LEGAL_VERSION,
        "redirect": target, "auth_variant": "sport",
    }, follow_redirects=False)
    assert registered.headers["location"] == target
    cabinet = await client.get(target, follow_redirects=False)
    assert cabinet.status_code == 200
    assert 'data-cabinet-return="/sport/sparta/schedule?coach=' in cabinet.text
    assert 'data-can-open-panel="false"' in cabinet.text
    assert 'data-authenticated="true"' in (await client.get("/sport/sparta/schedule")).text
    account = (await client.get(f"{base}/account")).json()
    assert account["bookings"][0]["id"] == str(guest.json()["booking_id"])
    assert account["bookings"][0]["participantId"] == account["participants"][0]["id"]
    async with db_session() as db:
        stranger = User(phone="+79990001199", full_name="Другой клиент", hashed_password="unused", role=UserRole.CLIENT)
        db.add(stranger)
        await db.flush()
        stranger_id = stranger.id
        await db.commit()
    owner_cookie = client.cookies.get("access_token")
    client.cookies.set("access_token", create_access_token(stranger_id))
    assert (await client.get(target)).status_code == 200
    assert (await client.get(f"{base}/account")).json()["bookings"] == []
    client.cookies.set("access_token", owner_cookie)

    fallback = await client.get("/sport/sparta/account?from=documents")
    assert 'data-cabinet-return="/sport/sparta"' in fallback.text
    unsafe = await client.get("/sport/sparta/account?from=//example.com/")
    assert 'data-cabinet-return="/sport/sparta"' in unsafe.text
    assert "Перейти в Руми Спорт" in (await client.get("/sport/bookings")).text

    client.cookies.clear()
    ordinary_login = await client.post("/api/v1/auth/login-web", data={
        "phone": phone, "password": "Testpass1", "redirect": "/profile",
    }, follow_redirects=False)
    assert ordinary_login.headers["location"] == "/profile"


async def test_sport_cabinet_panel_link_is_scoped_to_active_club_staff(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    owner_page = await client.get("/sport/sparta/account?from=schedule")
    assert 'data-can-open-panel="true"' in owner_page.text

    async with db_session() as db:
        users = [
            User(phone=f"+7999000181{index}", full_name=f"Проверка {index}",
                 hashed_password="unused", role=UserRole.CLIENT)
            for index in range(4)
        ]
        db.add_all(users)
        await db.flush()
        db.add(SportGymMember(organization_id=club_id, user_id=users[0].id, role="admin"))
        db.add(SportCoach(organization_id=club_id, user_id=users[1].id, name="Тренер"))
        db.add(SportGymMember(organization_id=club_id, user_id=users[2].id, role="admin", is_active=False))
        db.add(SportOrganization(slug="another-panel-club", name="Другой клуб", city="Томск"))
        await db.flush()
        other_id = await db.scalar(select(SportOrganization.id).where(SportOrganization.slug == "another-panel-club"))
        db.add(SportGymMember(organization_id=other_id, user_id=users[3].id, role="admin"))
        ids = [user.id for user in users]
        await db.commit()

    for index, user_id in enumerate(ids):
        client.cookies.set("access_token", create_access_token(user_id))
        page = await client.get("/sport/sparta/account?from=schedule")
        assert f'data-can-open-panel="{"true" if index < 2 else "false"}"' in page.text


async def test_sparta_athlete_details_are_independent_for_children_with_same_name(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session, slug="sparta")
    endpoint = f"{base}/account/participants"

    async def create(payload):
        response = await client.post(endpoint, json=payload)
        assert response.status_code == 200, response.text
        return response.json()["id"]

    parent = await create({"kind": "self", "name": "Имя Родителя", "height_cm": 175, "weight_kg": 70})
    first_details = {
        "kind": "child", "name": "Имя Ребёнка", "age": 10, "height_cm": 140,
        "request_key": "20b109b3-b72c-4a46-901a-580ac28f36d0",
    }
    first = await create(first_details)
    assert await create(first_details) == first
    second = await create({"kind": "child", "name": "Имя Ребёнка", "age": 12, "height_cm": 155})
    assert first != second
    updated = await client.put(f"{endpoint}/{first}", json={**first_details, "weight_kg": 35})
    assert updated.status_code == 200, updated.text
    account = (await client.get(f"{base}/account")).json()
    people = {item["id"]: item for item in account["participants"]}
    assert people[parent]["weight_kg"] == 70
    assert people[first]["height_cm"] == 140 and people[first]["weight_kg"] == 35
    assert people[second]["height_cm"] == 155 and "weight_kg" not in people[second]


async def test_weekly_payment_preview_checks_calendar_boundaries_without_saving(client, db_session):
    base, _ = await _sport_owner_panel(client, db_session, slug="sparta")
    settings = (await client.get(f"{base}/manage/payment-settings")).json()
    request = {
        "month": "2029-02-01", "price": 1000, "proration_method": "weekly", "proration_start_day": 11,
        "billing_period": "current", "proration_bands": [
            {"start": 11, "end": 17, "numerator": 2, "denominator": 3},
            {"start": 18, "end": 24, "numerator": 1, "denominator": 2},
            {"start": 25, "end": 31, "numerator": 1, "denominator": 3},
        ],
    }
    endpoint = f"{base}/manage/payment-settings/preview"
    result = await client.post(endpoint, json=request)
    assert result.status_code == 200, result.text
    february = result.json()["rows"]
    assert len(february) == 28
    assert {day: february[day - 1]["amount"] for day in (1, 10, 11, 17, 18, 24, 25, 28)} == {
        1: "1000.00", 10: "1000.00", 11: "666.67", 17: "666.67", 18: "500.00", 24: "500.00", 25: "333.33", 28: "333.33",
    }
    assert february[-1]["parts"][0]["bandEnd"] == "2029-02-28"
    december = await client.post(endpoint, json={**request, "month": "2029-12-01", "billing_period": "current_and_next"})
    assert december.status_code == 200, december.text
    december_rows = december.json()["rows"]
    assert len(december_rows) == 31
    assert december_rows[-1]["amount"] == "1333.33"
    assert december_rows[-1]["parts"][-1]["startsOn"] == "2030-01-01"
    invalid = await client.post(endpoint, json={**request, "proration_bands": request["proration_bands"][:-1]})
    assert invalid.status_code == 422, invalid.text
    assert (await client.get(f"{base}/manage/payment-settings")).json() == settings


async def test_second_club_combines_months_only_when_enabled(client, db_session, monkeypatch):
    from datetime import timezone
    from app.api.v1.endpoints import sport

    class DecemberClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2029, 12, 15, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(sport, "datetime", DecemberClock)
    base, club_id = await _sport_owner_panel(client, db_session, slug="second-payment-club")
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        club.payment_settings = {"proration_method": "daily", "proration_start_day": 11}
        db.add(SportMembershipPlan(
            organization_id=club_id, code="monthly-other", name="Абонемент", price=3000, monthly=True,
        ))
        await db.commit()
    single = (await client.get(f"{base}/membership-quote/monthly-other")).json()
    assert single["amount"] == "1645.16"
    assert len(single["parts"]) == 1
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        club.payment_settings = {**club.payment_settings, "include_next_month": True}
        await db.commit()
    combined = (await client.get(f"{base}/membership-quote/monthly-other")).json()
    assert combined["amount"] == "4645.16"
    assert [part["month"] for part in combined["parts"]] == ["2029-12", "2030-01"]


async def test_staff_can_delete_a_pending_payment_and_its_membership(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session)
    owner_cookie = client.cookies.get("access_token")
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        participant = SportParticipant(organization_id=club_id, user_id=club.creator_id,
                                       identity_key="self", name="Тестовый клиент", kind="self")
        outsider = User(phone="+79990001917", full_name="Другой клиент", hashed_password="unused", role=UserRole.CLIENT)
        db.add_all([participant, outsider])
        await db.flush()
        membership = SportClientMembership(participant_id=participant.id, plan_name="Тестовый",
                                           starts_on=date(2029, 12, 1), ends_on=date(2029, 12, 31))
        db.add(membership)
        await db.flush()
        pending = SportPayment(organization_id=club_id, membership_id=membership.id, member_name=participant.name,
                               plan_name="Тестовый", amount=1000, payment_date=date(2029, 12, 1), month="2029-12",
                               review_requested_at=datetime(2029, 12, 1, tzinfo=timezone.utc))
        paid = SportPayment(organization_id=club_id, member_name=participant.name, plan_name="Оплаченный",
                            amount=1000, payment_date=date(2029, 12, 1), month="2029-12", status="paid")
        db.add_all([pending, paid])
        await db.flush()
        pending_id, paid_id, membership_id, outsider_id = pending.id, paid.id, membership.id, outsider.id
        await db.commit()

    url = f"{base}/payments/{pending_id}"
    client.cookies.set("access_token", create_access_token(outsider_id))
    assert (await client.delete(url)).status_code == 403
    client.cookies.set("access_token", owner_cookie)
    assert (await client.delete(f"{base}/payments/{paid_id}")).status_code == 409
    deleted = await client.delete(url)
    assert deleted.status_code == 200, deleted.text
    assert (await client.delete(url)).status_code == 404
    journal = await client.get(f"{base}/manage/payment-journal", params={"month": "2029-12-01", "status": "review"})
    assert journal.json()["total"] == 0
    async with db_session() as db:
        assert await db.get(SportClientMembership, membership_id) is None
        assert await db.get(SportPayment, paid_id) is not None


async def test_manual_transfer_records_one_receipt_and_keeps_original_confirmation(client, db_session):
    import asyncio

    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    settings = {"methods": ["transfer"], "transfer_recipient": "Спортивный клуб", "transfer_details": "Счёт и БИК (пример)"}
    assert (await client.put(f"{base}/manage/payment-settings", json={"methods": ["transfer"]})).status_code == 422
    saved_settings = await client.put(f"{base}/manage/payment-settings", json=settings)
    assert saved_settings.status_code == 200, saved_settings.text
    async with db_session() as db:
        db.add(SportMembershipPlan(organization_id=club_id, code="transfer-month", name="Месячный тариф", price=3000, monthly=True))
        await db.commit()
    person = await client.post(f"{base}/account/participants", json={"kind": "child", "name": "Тест Перевод", "age": 11})
    participant_id = person.json()["id"]
    data = {"member_name": "Тест Перевод", "plan_code": "transfer-month", "participant_id": participant_id,
            "month": "2024-02", "request_key": str(uuid4())}
    first, repeated = await asyncio.gather(*(client.post(f"{base}/payments", data=data) for _ in range(2)))
    assert first.status_code == repeated.status_code == 200
    invoice = first.json()["payment"]
    assert repeated.json()["payment"]["id"] == invoice["id"]
    assert invoice["paidAt"] == "" and invoice["orderNumber"] == f"SPORT-{invoice['id']}"
    assert invoice["parts"][0]["basePrice"] == "3000.00"
    account = (await client.get(f"{base}/account")).json()
    assert account["paymentSettings"]["transfer_recipient"] == settings["transfer_recipient"]
    assert len(account["memberships"]) == 1
    assert (await client.post(f"{base}/account/payments/{invoice['id']}/review")).status_code == 200
    endpoint = f"{base}/payments/{invoice['id']}/status"
    assert (await client.post(endpoint, data={"status": "paid"})).status_code == 422
    confirmed = await client.post(endpoint, data={"status": "paid", "method": "Перевод по реквизитам", "paid_on": "2024-02-02"})
    assert confirmed.status_code == 200, confirmed.text
    retry = await client.post(endpoint, data={"status": "paid", "method": "Наличные", "paid_on": "2024-02-03"})
    assert retry.json()["payment"] == confirmed.json()["payment"]
    journal = await client.get(f"{base}/manage/payment-journal", params={"month": "2024-02-01", "status": "paid", "method": "transfer",
        "purchase": "monthly", "gym": "all-club-venues", "search": "8 (999) 000-18-00"})
    assert journal.status_code == 200, journal.text
    row, = journal.json()["payments"]
    assert row["participantId"] == participant_id and row["allGyms"] and row["paidAt"] == "2024-02-02"

    paid = await client.post(f"{base}/payments", data={**data, "request_key": str(uuid4()), "month": "2024-03",
        "paid_on": "2024-03-04", "method": "Перевод по реквизитам"})
    assert paid.status_code == 200, paid.text
    assert paid.json()["payment"]["paidAt"] == "2024-03-04"
    members = await client.get(f"{base}/manage/active-members", params={"as_of": "2024-03-05"})
    assert [row["id"] for row in members.json()["members"]] == [participant_id]


async def test_individual_payment_uses_the_booking_gym_and_filters_bookings(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        owner_id = await db.scalar(select(SportOrganization.creator_id).where(SportOrganization.id == club_id))
        booking = SportBooking(organization_id=club_id, client_id=owner_id, contact_name="Клиент оплаты",
            kind="individual", participant="self", price=1700, status="confirmed", requested_date=date(2024, 2, 4),
            requested_gym="Зал индивидуальных", requested_discipline="Индивидуальная тренировка")
        db.add(booking)
        await db.flush()
        booking_id = booking.id
        await db.commit()
    endpoint = f"{base}/bookings/{booking_id}/payment"
    created = await client.post(endpoint)
    assert created.status_code == 200, created.text
    invoice = created.json()["payment"]
    assert (await client.post(endpoint)).json()["payment"]["id"] == invoice["id"]
    assert invoice["amount"] == 1700 and invoice["membershipId"] is None
    pending = await client.get(f"{base}/manage/bookings", params={"kind": "individual", "payment_status": "pending"})
    assert pending.status_code == 200, pending.text
    assert [(row["id"], row["paymentStatus"]) for row in pending.json()["bookings"]] == [(str(booking_id), "pending")]
    parameters = {"month": "2024-02-01", "purchase": "individual", "gym": "Зал индивидуальных"}
    journal = await client.get(f"{base}/manage/payment-journal", params=parameters)
    assert journal.status_code == 200, journal.text
    row, = journal.json()["payments"]
    assert row["bookingId"] == booking_id and row["gym"] == parameters["gym"] and not row["allGyms"]
    assert (await client.get(f"{base}/manage/payment-journal", params={**parameters, "status": "paid"})).json()["total"] == 0


async def test_payment_journal_keeps_old_reviews_and_matches_report_totals(client, db_session):
    from datetime import date, timezone
    from app.models.sport import SportPayment

    base, club_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        early = SportPayment(organization_id=club_id, member_name="Ранняя сверка", plan_name="Абонемент",
                             amount=900, payment_date=date(2029, 11, 1), month="2029-11",
                             review_requested_at=datetime(2029, 11, 2, tzinfo=timezone.utc))
        confirmed = SportPayment(organization_id=club_id, member_name="Декабрьский абонемент", plan_name="Абонемент",
                                 amount=3500, payment_date=date(2029, 12, 1), month="2029-12",
                                 status="paid", paid_at=datetime(2030, 1, 2, tzinfo=timezone.utc))
        db.add_all([early, confirmed])
        await db.flush()
        early_id = str(early.id)
        db.add_all([SportPayment(organization_id=club_id, member_name=f"Участник {i}", plan_name="Абонемент",
                                 amount=10, payment_date=date(2029, 12, 2), month="2029-12")
                    for i in range(501)])
        await db.commit()

    reviews = await client.get(f"{base}/manage/payment-journal", params={"month": "2029-12-01", "status": "review"})
    assert reviews.status_code == 200, reviews.text
    result = reviews.json()
    assert result["summary"]["reviewCount"] == result["total"] == 1
    assert result["payments"][0]["id"] == early_id
    assert result["summary"]["paidForMonth"] == 3500
    assert result["summary"]["received"] == 0
    january = (await client.get(f"{base}/manage/payment-journal", params={"month": "2030-01-01"})).json()
    assert january["summary"]["received"] == 3500 and january["summary"]["paidForMonth"] == 0
    received = await client.get(f"{base}/manage/payment-journal", params={"month": "2030-01-01", "status": "received"})
    assert received.status_code == 200, received.text
    assert received.json()["total"] == 1
    assert received.json()["payments"][0]["month"] == "2029-12"
    outstanding = await client.get(f"{base}/manage/payment-journal", params={"month": "2029-12-01", "status": "outstanding"})
    assert outstanding.status_code == 200, outstanding.text
    assert outstanding.json()["total"] == 501
    report = (await client.get(f"{base}/manage/reports/payments",
                              params={"start": "2029-12-01", "end": "2029-12-31"})).json()
    for key in ("received", "paidForMonth", "pending"):
        assert report["summary"][key] == result["summary"][key]
    unpaid = (await client.get(f"{base}/manage/payment-journal",
                               params={"month": "2029-12-01", "status": "pending", "page": 2})).json()
    assert unpaid["total"] == 501 and len(unpaid["payments"]) == 30
    csv_dec = await client.get(f"{base}/manage/reports/payments",
                               params={"start": "2029-12-01", "end": "2029-12-31", "format": "csv"})
    assert len(csv_dec.text.splitlines()) == 1


async def test_sport_group_booking_uses_club_clock_near_midnight_and_start(client, db_session, monkeypatch):
    from datetime import date, timezone
    from app.api.v1.endpoints import sport

    day = date(2029, 12, 1)
    await _seed_organization(db_session, day, slug="western-club")
    await _seed_organization(db_session, day, slug="eastern-club")
    async with db_session() as db:
        clubs = (await db.scalars(select(SportOrganization))).all()
        for club in clubs:
            club.payment_settings = {"method": "club", "timezone": "America/Los_Angeles" if club.slug == "western-club" else "Asia/Tomsk"}
        for training in (await db.scalars(select(SportTraining))).all():
            training.start_time, training.end_time = time(16), time(17)
        await db.commit()

    class Clock(datetime):
        instant = datetime(2029, 12, 1, 23, 59, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(sport, "datetime", Clock)
    east = await client.post("/api/v1/sport/organizations/eastern-club/bookings", json=_booking_payload(day))
    assert east.status_code == 400, east.text
    west = await client.post("/api/v1/sport/organizations/western-club/bookings", json=_booking_payload(day))
    assert west.status_code == 201, west.text
    Clock.instant = datetime(2029, 12, 2, 0, 0, tzinfo=timezone.utc)
    started = await client.post("/api/v1/sport/organizations/western-club/bookings", json=_booking_payload(day))
    assert started.status_code == 400, started.text
    assert 'data-club-timezone="America/Los_Angeles"' in (await client.get("/sport/western-club/schedule")).text

async def test_trial_followup_worklist_matches_summary_and_saves_client_contact(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    person = (await client.post(
        f"{base}/account/participants", json={"kind": "child", "name": "Анна", "age": 10},
    )).json()["id"]
    profile = (await client.get(f"{base}/manage")).json()
    today = date.fromisoformat(profile["today"])
    async with db_session() as db:
        athlete = await db.get(SportParticipant, person)
        db.add(SportBooking(
            organization_id=club_id, client_id=athlete.user_id, participant_id=person,
            contact_name="Анна", participant="child", kind="Пробное", requested_gym="Зал",
            requested_date=today, requested_discipline="Борьба", status="came",
        ))
        await db.commit()
    report = await client.get(f"{base}/manage/reports/trial-followups", params={"start": today, "end": today})
    assert report.status_code == 200, report.text
    assert report.json() == {"total": 1, "followups": [{
        "id": person, "name": "Анна", "visited_on": today.isoformat(), "next_on": None, "responsible": None,
    }]}
    assert (await client.get(f"{base}/manage")).json()["attention"]["unconverted"] == report.json()["total"]
    overview = f"{base}/manage/clients/{person}/overview"
    assert (await client.get(overview)).json()["lastVisit"] == today.isoformat()
    data = {"next_on": today.isoformat(), "responsible": "Администратор", "outcome": "Перезвонить"}
    saved = await client.put(f"{base}/manage/clients/{person}/followup", json=data)
    assert saved.status_code == 200, saved.text
    assert (await client.get(overview)).json()["followup"] == data
    refreshed = await client.get(f"{base}/manage/reports/trial-followups", params={"start": today, "end": today})
    assert refreshed.json()["followups"][0]["next_on"] == data["next_on"]


async def test_sparta_one_day_plan_persists_training_date_and_assignment(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        coach = SportCoach(organization_id=club_id, name="Тренер")
        db.add(coach)
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == club_id))
        training.coach_id = coach.id
        training.venue_id = await db.scalar(select(SportVenue.id).where(SportVenue.organization_id == club_id))
        await db.commit()
    created = await client.post(f"{base}/manage/plans", json={
        "code": "one-day", "name": "Одно занятие", "booking_kind": "group", "price": 500,
        "monthly": False, "checkout_settings": {
            "assignment": True, "choose_start_date": True, "duration_days": 1, "variants": [1], "base_lessons": 1,
        },
    })
    assert created.status_code == 200, created.text
    plan, = [plan for plan in (await client.get(f"{base}/catalog")).json()["plans"] if plan["id"] == "one-day"]
    assert plan["checkout_settings"]["choose_start_date"] is True
    participant = await client.post(f"{base}/account/participants", json={"kind": "self", "name": "Иван Иванов"})
    assert participant.status_code == 200, participant.text
    participant_id = participant.json()["id"]
    today = date.fromisoformat((await client.get(f"{base}/account")).json()["asOf"])
    choice, = (await client.get(f"{base}/membership-assignments?plan_code=one-day")).json()
    params = {"participant_id": participant_id, "coach_id": choice["coachId"], "venue_id": choice["venueId"], "lessons": 1}
    quote_url = f"{base}/membership-quote/one-day"
    first = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    assert (await client.get(quote_url, params=params)).status_code == 422
    assert (await client.get(quote_url, params={**params, "start_date": today - timedelta(days=1)})).status_code == 422
    assert (await client.get(quote_url, params={"participant_id": participant_id, "start_date": first})).status_code == 422
    assert (await client.get(quote_url, params={**params, "start_date": first, "lessons": 3})).status_code == 422
    payment_ids = []
    for day in (first, first + timedelta(days=1)):
        args = {**params, "start_date": day.isoformat()}
        quoted = await client.get(quote_url, params=args)
        assert quoted.status_code == 200, quoted.text
        quote = quoted.json()
        assert quote["startsOn"] == quote["endsOn"] == day.isoformat()
        assert quote["amount"] == "500.00"
        body = {**args, "plan_code": "one-day", "expected": quote, "request_key": str(uuid4())}
        invoice = await client.post(f"{base}/account/memberships", json=body)
        assert invoice.status_code == 200, invoice.text
        payment = invoice.json()["payment"]
        assert payment["parts"][0]["assignment"] == choice
        assert payment["parts"][0]["startsOn"] == day.isoformat()
        replay = await client.post(f"{base}/account/memberships", json=body)
        assert replay.json()["payment"]["id"] == payment["id"]
        payment_ids.append(payment["id"])
    assert len(set(payment_ids)) == 2


async def test_sparta_package_paid_volume_and_trial_directory(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        coach = SportCoach(organization_id=club_id, name="Тренер")
        db.add_all([coach, SportMembershipPlan(organization_id=club_id, code="base", name="Пакет",
                                              price=5000, monthly=True)])
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == club_id))
        training.coach_id = coach.id
        training.venue_id = await db.scalar(select(SportVenue.id).where(SportVenue.organization_id == club_id))
        await db.commit()
    person = (await client.post(f"{base}/account/participants", json={"kind": "child", "name": "Анна", "age": 10})).json()["id"]
    choice, = (await client.get(f"{base}/membership-assignments")).json()
    params = {"participant_id": person, "coach_id": choice["coachId"], "venue_id": choice["venueId"]}
    quote_url = f"{base}/membership-quote/base"
    assert (await client.get(quote_url, params={**params, "lessons": 3, "venue_id": 999999})).status_code == 422
    async def directory(cohort, **filters):
        response = await client.get(f"{base}/manage/clients", params={"cohort": cohort, **filters})
        assert response.status_code == 200, response.text
        return [r["participant_id"] for r in response.json()["clients"]]
    async def volume(month):
        account = (await client.get(f"{base}/account")).json()
        return sum(part["lessons"] for m in account["memberships"] if m["participantId"] == person
                   and m["payment"]["status"] == "paid" for part in m["payment"]["parts"] if part["month"] == month)
    for count, price in [(3, "1250.00"), (6, "2500.00"), (8, "3333.33"), (12, "5000.00")]:
        args = {**params, "lessons": count}
        quote = (await client.get(quote_url, params=args)).json()
        assert quote["amount"] == price
        if count > 6:
            continue
        body = {**args, "plan_code": "base", "request_key": str(uuid4()), "expected": quote}
        invoice = await client.post(f"{base}/account/memberships", json=body)
        assert invoice.status_code == 200, invoice.text
        payment = invoice.json()["payment"]
        assert payment["parts"][0]["assignment"] == choice
        assert await volume(payment["month"]) == (0 if count == 3 else 3)
        if count == 3:
            assert await directory("active") == []
        url = f"{base}/payments/{payment['id']}/status"
        assert (await client.post(f"{base}/account/payments/{payment['id']}/review")).status_code == 200
        for _ in range(2):
            confirmed = await client.post(url, data={"status": "paid", "method": "QR"})
            assert confirmed.status_code == 200, confirmed.text
        replay = await client.post(f"{base}/account/memberships", json=body)
        assert replay.json()["payment"]["id"] == payment["id"]
        assert await volume(payment["month"]) == (3 if count == 3 else 9)
        assert await directory("active") == [person]
        next_month = date.fromisoformat(quote["endsOn"]) + timedelta(days=1)
        assert await volume(next_month.strftime("%Y-%m")) == 0
        assert await directory("active", month=next_month.isoformat()) == []
    async with db_session() as db:
        athlete = await db.get(SportParticipant, person)
        trial = SportBooking(organization_id=club_id, client_id=athlete.user_id, participant_id=person,
                             contact_name="Анна", participant="child", kind="Пробное", requested_gym="Зал",
                             requested_discipline="Борьба", status="confirmed")
        db.add(trial)
        await db.commit()
        trial_id = trial.id
    assert (await client.post(f"{base}/manage/profile", json={"track_attendance": False})).status_code == 200
    assert await directory("trial") == []
    assert (await client.post(f"{base}/bookings/{trial_id}/status", data={"status": "came"})).status_code == 200
    assert await directory("trial") == await directory("active") == [person]
    assert (await client.delete(f"{base}/bookings/{trial_id}")).status_code == 409
    month = payment["month"]
    quote = await client.get(f"{base}/manage/membership-quote/base",
                             params={**params, "lessons": 3, "month": month + "-01"})
    assert quote.status_code == 200 and quote.json()["amount"] == "1250.00", quote.text
    form = {**params, "lessons": 3, "plan_code": "base", "month": month,
            "member_name": "Анна", "expected_amount": "1250.00", "request_key": str(uuid4()),
            "paid_on": payment["date"], "method": "QR"}
    first = await client.post(f"{base}/payments", data=form)
    again = await client.post(f"{base}/payments", data=form)
    assert first.status_code == 200 and first.json() == again.json(), first.text
    assert await volume(month) == 12


async def test_generic_group_package_uses_configured_lesson_count_and_coach_scope(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session)
    async with db_session() as db:
        coach = SportCoach(organization_id=club_id, name="Тренер клуба")
        db.add(coach)
        await db.flush()
        training = await db.scalar(select(SportTraining).where(SportTraining.organization_id == club_id))
        venue_id = await db.scalar(select(SportVenue.id).where(SportVenue.organization_id == club_id))
        training.coach_id = coach.id
        training.venue_id = venue_id
        coach_id = coach.id
        await db.commit()

    created = await client.post(f"{base}/manage/plans", json={
        "code": "flexible-package",
        "booking_kind": "group",
        "name": "Пакет 10 занятий",
        "price": 4200,
        "checkout_settings": {
            "assignment": True,
            "variants": [4, 10],
            "base_lessons": 10,
            "coaches": [coach_id],
            "venues": [venue_id],
        },
    })
    assert created.status_code == 200, created.text

    choices = (await client.get(f"{base}/membership-assignments", params={"plan_code": "flexible-package"})).json()
    assert len(choices) == 1
    assert choices[0]["coachId"] == coach_id

    participant = (await client.post(f"{base}/account/participants", json={
        "kind": "child", "name": "Анна", "age": 10,
    })).json()["id"]
    params = {
        "participant_id": participant,
        "coach_id": coach_id,
        "venue_id": venue_id,
    }
    quote = await client.get(f"{base}/membership-quote/flexible-package", params={**params, "lessons": 4})
    assert quote.status_code == 200, quote.text
    assert quote.json()["amount"] == "1680.00"
    invalid_count = await client.get(f"{base}/membership-quote/flexible-package", params={**params, "lessons": 3})
    assert invalid_count.status_code == 422



async def test_last_sport_promo_reservation_is_atomic(client, db_session, monkeypatch):
    import asyncio
    from app.api.v1.endpoints import sport

    class ClubClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2029, 12, 12, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(sport, "datetime", ClubClock)

    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        club.payment_settings = {"proration_method": "weekly", "proration_start_day": 11, "proration_bands": [
            {"start": 11, "end": 18, "numerator": 2, "denominator": 3},
            {"start": 19, "end": 25, "numerator": 1, "denominator": 2},
            {"start": 26, "end": 31, "numerator": 1, "denominator": 4}]}
        db.add(SportMembershipPlan(organization_id=club_id, code="unlimited", name="Безлимит", price=6000, monthly=True))
        await db.commit()
    people = [(await client.post(f"{base}/account/participants", json={"kind": "child", "name": name, "age": 10})).json()["id"]
              for name in ("Анна", "Иван")]
    terms = {"name": "Акция", "starts": "2020-01-01", "ends": "2099-12-31", "unit": "percent", "value": "10", "state": "enabled"}
    assert (await client.post(f"{base}/manage/promotions", json=terms)).status_code == 200
    limited = {**terms, "code": " Last ", "value": "25", "total_limit": 1, "account_limit": 1}
    offer = (await client.post(f"{base}/manage/promotions", json=limited)).json()["id"]
    bodies = []
    for person in people:
        args = {"participant_id": person, "promo_code": " LAST ", "billing_period": "current"}
        quoted = await client.get(f"{base}/membership-quote/unlimited", params=args)
        assert quoted.status_code == 200, quoted.text
        quote = quoted.json()
        assert quote["amount"] == "3000.00" and quote["parts"][0]["originalAmount"] == "4000.00"
        assert quote["parts"][0]["promotion"]["id"] == offer
        bodies.append({**args, "plan_code": "unlimited", "expected": quote, "request_key": str(uuid4())})
    responses = await asyncio.gather(*(client.post(f"{base}/account/memberships", json=body) for body in bodies))
    assert sorted(row.status_code for row in responses) == [200, 409], [r.text for r in responses]
    winner = next(i for i, row in enumerate(responses) if row.status_code == 200)
    payment = responses[winner].json()["payment"]
    assert (await client.post(f"{base}/manage/promotions", params={"offer_id": offer},
                              json={**limited, "state": "disabled"})).status_code == 200
    for _ in range(2):
        result = await client.post(f"{base}/payments/{payment['id']}/status", data={"status": "paid", "method": "QR"})
        assert result.status_code == 200, result.text
    replay = (await client.post(f"{base}/account/memberships", json=bodies[winner])).json()["payment"]
    assert replay["parts"] == payment["parts"]
    assert replay["amount"] == 3000 and replay["id"] == payment["id"]


async def test_trial_archiving_preserves_booking_with_linked_payment(client, db_session):
    from app.models.sport import SportBookingEvent
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        trial = SportBooking(organization_id=club_id, client_id=club.creator_id, contact_name="Спортсмен",
                             participant="self", kind="Пробное", requested_gym="Зал", requested_discipline="Борьба",
                             status="confirmed")
        db.add(trial)
        await db.flush()
        payment = SportPayment(organization_id=club_id, client_id=club.creator_id, booking_id=trial.id,
                               member_name="Спортсмен", plan_name="Пробное", amount=150, status="paid", method="QR",
                               month="2029-12", payment_date=date(2029,12,1))
        db.add(payment)
        await db.commit()
        trial_id, payment_id = trial.id, payment.id
    url = f"{base}/bookings/{trial_id}"
    assert (await client.delete(url)).status_code == 409
    assert (await client.post(f"{base}/payments/{payment_id}/status", data={"status":"pending"})).status_code == 200
    assert (await client.delete(url)).status_code == 409
    async with db_session() as db:
        assert (await db.get(SportBooking, trial_id)).status == "confirmed"
        assert (await db.get(SportPayment, payment_id)).amount == 150
        events = (await db.scalars(select(SportBookingEvent).order_by(SportBookingEvent.id))).all()
        assert [e.action for e in events] == ["payment_unconfirmed"]
        assert all(e.booking_id == trial_id and e.details["paymentId"] == payment_id for e in events)


async def test_sparta_certificate_requires_paid_order_and_hides_sender(client, db_session):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        db.add(SportMembershipPlan(organization_id=club_id, code="gift", name="Подарочный сертификат", price=1500))
        await db.commit()
    body = {"plan_code": "gift", "request_key": str(uuid4()), "buyer_name": "Покупатель",
            "buyer_phone": "+79993334455", "giver_name": "Даритель", "recipient_name": "Получатель",
            "anonymous": True, "pd_consent": True}
    order = (await client.post(f"{base}/account/gifts", json=body)).json()
    path = f"{base}/account/gifts/{order['payment']['id']}"
    assert "certificateCode" not in order and (await client.get(path + "/card.pdf")).status_code == 404
    assert (await client.post(f"{base}/payments/{order['payment']['id']}/status", data={"status":"paid","method":"QR"})).status_code == 200
    issued = (await client.get(path)).json()
    assert issued["gift"]["giver"] is None
    pdf = await client.get(path + "/card.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    client.cookies.clear()
    verified = await client.get(f"{base}/certificates/{issued['certificateCode']}")
    assert verified.json() == {"status": "Действителен"}
    assert (await client.get(path + "/card.pdf")).status_code == 401


@pytest.mark.parametrize("next_month", [False, True])
async def test_sparta_admin_adjusts_only_unpaid_monthly_invoice(client, db_session, next_month):
    import json
    from decimal import Decimal
    from app.models.models import AdminAudit

    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    owner_token = client.cookies.get("access_token")
    today = datetime.now(ZoneInfo("Asia/Novosibirsk")).date()
    first = today.replace(day=1)
    if next_month:
        first = (first + timedelta(days=32)).replace(day=1)
    month = first.strftime("%Y-%m")
    end = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    qr_url = "/static/test-sparta-requisites.png"
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        club.payment_settings = {"method": "qr", "methods": ["qr"], "qr_url": qr_url}
        parent = User(phone="+79990001805", full_name="Родитель", hashed_password="unused", role=UserRole.CLIENT)
        admin = User(phone="+79990001806", full_name="Администратор", hashed_password="unused", role=UserRole.CLIENT)
        plan = SportMembershipPlan(organization_id=club_id, code="adjustment-test", name="Абонемент",
                                   price=4000, monthly=True, checkout_settings={"assignment": False})
        db.add_all([parent, admin, plan])
        await db.flush()
        db.add(SportGymMember(organization_id=club_id, user_id=admin.id, role="admin",
                              permissions={"view_finances": True, "confirm_payments": True}))
        child = SportParticipant(user_id=parent.id, organization_id=club_id, kind="child", name="Анна", age=10, identity_key="anna-test")
        db.add(child)
        await db.flush()
        membership = SportClientMembership(participant_id=child.id, plan_id=plan.id, plan_name=plan.name,
                                          starts_on=first, ends_on=end)
        db.add(membership)
        await db.flush()
        payment = SportPayment(organization_id=club_id, client_id=parent.id, membership_id=membership.id,
            plan_id=plan.id, member_name=child.name, plan_name=plan.name, amount=4000, payment_date=today,
            month=month, status="pending", due_date=end, valid_until=end,
            period_parts={month: {"amount": "4000.00", "basePrice": "4000.00", "kind": "full",
                "startsOn": first.isoformat(), "endsOn": end.isoformat(), "dueDate": end.isoformat()}})
        db.add(payment)
        await db.commit()
        payment_id, admin_id, parent_id, plan_id = payment.id, admin.id, parent.id, plan.id
        child_id = child.id

    endpoint = f"{base}/manage/payments/{payment_id}/amount"
    payload = {"expected_amount": "4000", "amount": "3000.25", "reason": "Перерасчёт по договорённости"}
    client.cookies.set("access_token", create_access_token(parent_id))
    assert (await client.put(endpoint, json=payload)).status_code == 403
    client.cookies.set("access_token", create_access_token(admin_id))
    journal = f"{base}/manage/payment-journal?month={first.isoformat()}"
    assert (await client.get(journal)).json()["payments"][0]["canAdjustAmount"] is True
    assert (await client.put(endpoint, json={**payload, "amount": "1.001"})).status_code == 422
    assert (await client.put(endpoint, json={**payload, "reason": "  "})).status_code == 422
    changed = await client.put(endpoint, json=payload)
    assert changed.status_code == 200, changed.text
    value = changed.json()["payment"]
    assert value["amount"] == 3000.25 and value["parts"][0]["amount"] == "3000.25"
    assert value["parts"][0]["manualAdjustment"] is True
    assert (await client.get(journal)).json()["summary"]["pending"] == 3000.25
    assert (await client.put(endpoint, json=payload)).status_code == 409

    async with db_session() as db:
        audit = await db.scalar(select(AdminAudit).where(AdminAudit.target_id == payment_id,
                                                         AdminAudit.action == "sport_payment_amount_adjusted"))
        assert audit.actor_id == admin_id
        detail = json.loads(audit.detail)
        assert [detail[key] for key in ("month", "old_amount", "new_amount", "reason")] == [
            month, "4000.00", "3000.25", payload["reason"],
        ]
        assert (await db.get(SportMembershipPlan, plan_id)).price == Decimal("4000")

    client.cookies.set("access_token", create_access_token(parent_id))
    account = await client.get(f"{base}/account")
    assert account.json()["memberships"][0]["payment"]["amount"] == 3000.25
    assert account.json()["paymentSettings"]["qr_url"] == qr_url
    assert payload["reason"] not in account.text
    refresh = await client.get(f"{base}/membership-quote/adjustment-test",
        params={"participant_id": child_id, "refresh_payment_id": payment_id})
    assert refresh.status_code == 409 and "Сумма согласована клубом" in refresh.text
    review = f"{base}/account/payments/{payment_id}/review"
    assert (await client.post(f"{review}?expected_amount=4000")).status_code == 409
    assert (await client.post(f"{review}?expected_amount=3000.25")).status_code == 200

    client.cookies.set("access_token", owner_token)
    fresh_payload = {**payload, "expected_amount": "3000.25", "amount": "2900"}
    assert (await client.put(endpoint, json=fresh_payload)).status_code == 409
    confirm = f"{base}/payments/{payment_id}/status"
    assert (await client.post(confirm, data={"status": "paid", "method": "Наличные", "expected_amount": "4000"})).status_code == 409
    paid = await client.post(confirm, data={"status": "paid", "method": "Наличные", "expected_amount": "3000.25"})
    assert paid.status_code == 200, paid.text
    assert (await client.put(endpoint, json=fresh_payload)).status_code == 409
    assert (await client.get(journal)).json()["payments"][0]["canAdjustAmount"] is False
