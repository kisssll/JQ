import re

from sqlalchemy import select

from app.core.config import settings
from app.core.security import get_password_hash, verify_password
from app.models.models import AdminAudit, ConsentDocument, User, UserConsent, UserRole
from app.web.pages.admin_panel import _users_tab
from app.web.pages.legal import BUSINESS_OFFER_VERSION, LEGAL_VERSION


ADMIN_PHONE = "+79994440001"
NEW_PHONE = "+79994440002"


def test_admin_users_tab_exposes_account_creation_form():
    page = _users_tab([], me_id=1)

    assert 'action="/api/v1/admin/users/create"' in page
    assert 'name="roles" value="sport_representative"' in page
    assert "членство назначается отдельно" in page


async def _login_admin(client, db_session):
    async with db_session() as db:
        db.add(User(
            phone=ADMIN_PHONE,
            full_name="Старший Администратор",
            hashed_password=get_password_hash("Adminpass1"),
            role=UserRole.ADMIN,
            is_senior_admin=True,
        ))
        await db.commit()
    response = await client.post(
        "/api/v1/auth/login",
        json={"phone": ADMIN_PHONE, "password": "Adminpass1"},
    )
    client.cookies.set("access_token", response.json()["access_token"])


async def test_senior_admin_creates_business_account_and_onboarding_is_enforced(
    client, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "TG_BOT_USERNAME", "rumi_test_bot")
    monkeypatch.setattr(settings, "MAX_BOT_USERNAME", "rumi_test_max_bot")
    await _login_admin(client, db_session)
    created = await client.post(
        "/api/v1/admin/users/create",
        data={
            "full_name": "  Новый   Представитель  ",
            "phone": "8 (999) 444-00-02",
            "roles": ["sport_representative", "model"],
        },
    )
    assert created.status_code == 200
    assert created.headers["cache-control"] == "no-store"
    temporary_password = re.search(r"<code>([^<]+)</code>", created.text).group(1)

    async with db_session() as db:
        user = (await db.execute(select(User).where(User.phone == NEW_PHONE))).scalar_one()
        user_id = user.id
        assert user.full_name == "Новый Представитель"
        assert user.role == UserRole.BUSINESS
        assert user.additional_roles == ["model"]
        assert user.is_model
        assert user.admin_onboarding_step == "consent"
        assert (await db.execute(
            select(AdminAudit).where(AdminAudit.action == "create_user", AdminAudit.target_id == user_id)
        )).scalar_one_or_none()

    login = await client.post(
        "/api/v1/auth/login-web",
        data={"phone": NEW_PHONE, "password": temporary_password},
    )
    assert login.status_code == 302
    assert login.headers["location"] == "/first-login"
    assert (await client.get("/api/v1/users/me")).status_code == 403

    consent_page = await client.get("/first-login")
    assert consent_page.status_code == 200
    assert 'name="business_offer"' in consent_page.text
    incomplete = await client.post(
        "/api/v1/auth/admin-onboarding/consent",
        data={
            "pd_consent": "1", "terms_accepted": "1",
            "legal_version": LEGAL_VERSION,
            "business_offer_version": BUSINESS_OFFER_VERSION,
        },
    )
    assert incomplete.headers["location"] == "/first-login?error=consent"
    async with db_session() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
        assert user.admin_onboarding_step == "consent"

    accepted = await client.post(
        "/api/v1/auth/admin-onboarding/consent",
        data={
            "pd_consent": "1", "terms_accepted": "1", "business_offer": "1",
            "legal_version": LEGAL_VERSION,
            "business_offer_version": BUSINESS_OFFER_VERSION,
        },
    )
    assert accepted.headers["location"] == "/first-login"
    async with db_session() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
        assert user.admin_onboarding_step == "password"
        documents = set((await db.scalars(
            select(UserConsent.document).where(
                UserConsent.user_id == user_id,
                UserConsent.source == "admin_onboarding",
            )
        )).all())
        assert documents == {ConsentDocument.PD_CONSENT, ConsentDocument.TERMS, ConsentDocument.OFFER}

    wrong_temporary = await client.post(
        "/api/v1/auth/admin-onboarding/password",
        data={
            "temporary_password": "wrong",
            "new_password": "Newpass123",
            "confirm_password": "Newpass123",
        },
    )
    assert wrong_temporary.headers["location"] == "/first-login?error=password"

    changed = await client.post(
        "/api/v1/auth/admin-onboarding/password",
        data={
            "temporary_password": temporary_password,
            "new_password": "Newpass123",
            "confirm_password": "Newpass123",
        },
    )
    assert changed.headers["location"] == "/first-login"
    async with db_session() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
        assert user.admin_onboarding_step == "messengers"
        assert verify_password("Newpass123", user.hashed_password)

    messenger_page = await client.get("/first-login")
    assert 'href="https://t.me/rumi_test_bot"' in messenger_page.text
    assert 'href="https://max.ru/rumi_test_max_bot"' in messenger_page.text
    assert "Этот шаг можно пропустить" in messenger_page.text

    finished = await client.post("/api/v1/auth/admin-onboarding/finish")
    assert finished.headers["location"] == "/profile"
    assert (await client.get("/api/v1/users/me")).status_code == 200
    async with db_session() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
        assert user.admin_onboarding_step is None


async def test_existing_accounts_do_not_enter_admin_onboarding(client, db_session):
    async with db_session() as db:
        db.add(User(
            phone="+79994440003",
            full_name="Существующий Клиент",
            hashed_password=get_password_hash("Existingpass1"),
            role=UserRole.CLIENT,
        ))
        await db.commit()
    login = await client.post(
        "/api/v1/auth/login-web",
        data={"phone": "+79994440003", "password": "Existingpass1", "redirect": "/profile"},
    )
    assert login.status_code == 302
    assert login.headers["location"] == "/profile"


async def test_regular_user_cannot_create_accounts(client, db_session):
    async with db_session() as db:
        db.add(User(
            phone="+79994440004",
            full_name="Обычный Клиент",
            hashed_password=get_password_hash("Clientpass1"),
            role=UserRole.CLIENT,
        ))
        await db.commit()
    await client.post(
        "/api/v1/auth/login-web",
        data={"phone": "+79994440004", "password": "Clientpass1"},
    )
    denied = await client.post(
        "/api/v1/admin/users/create",
        data={"full_name": "Новый Клиент", "phone": "+79994440005", "roles": "client"},
    )
    assert denied.status_code == 302
    assert denied.headers["location"] == "/login?redirect=/admin"
