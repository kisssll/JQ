from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, get_password_hash
from app.models.models import User, UserRole
from app.models.sport import SportCoach, SportGymMember, SportOrganization
from tests.test_sport_api import _sport_owner_panel


WORKSPACE = "/sport/business/clubs/sparta"
DETAIL = "?date=2026-12-12&training=example%2B1&booking=3"


async def test_old_sparta_admin_link_returns_to_booking_context_after_login(client, db_session):
    _, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        club = await db.get(SportOrganization, club_id)
        owner = await db.get(User, club.creator_id)
        owner.hashed_password = get_password_hash("Testpass1")
        phone = owner.phone
        await db.commit()
    client.cookies.clear()

    for old in ("/sport/sparta/admin", "/sport/sparta/admin/"):
        redirect = await client.get(old + DETAIL)
        assert redirect.status_code == 302
        assert redirect.headers["location"] == WORKSPACE + DETAIL

    guest = await client.get(WORKSPACE + DETAIL)
    assert guest.status_code == 302
    login = urlsplit(guest.headers["location"])
    assert login.path == "/sport/login"
    assert parse_qs(login.query)["redirect"] == [WORKSPACE + DETAIL]
    signed_in = await client.post("/api/v1/auth/login-web", data={
        "phone": phone, "password": "Testpass1",
        "redirect": WORKSPACE + DETAIL, "auth_variant": "sport",
    })
    assert signed_in.headers["location"] == WORKSPACE + DETAIL

    panel = await client.get(signed_in.headers["location"])
    assert panel.status_code == 200
    assert panel.headers["cache-control"] == "private, no-store"
    assert 'data-admin-workspace="true"' in panel.text
    assert 'data-gym-slug="sparta"' in panel.text
    assert "noindex, nofollow" in panel.text


@pytest.mark.parametrize(("role", "active", "expected"), [
    ("manager", True, 200),
    ("trainer", True, 200),
    ("trainer", False, 403),
    ("admin", False, 403),
    ("outsider", True, 403),
    ("platform_admin", True, 200),
])
async def test_workspace_uses_the_same_club_access_as_management_api(client, db_session, role, active, expected):
    base, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    async with db_session() as db:
        user = User(phone="+79990001980", full_name="Сотрудник", hashed_password="unused",
                    role=UserRole.ADMIN if role == "platform_admin" else UserRole.CLIENT)
        db.add(user)
        await db.flush()
        if role == "trainer":
            db.add(SportCoach(organization_id=club_id, user_id=user.id, name="Тренер", is_active=active))
        elif role in {"manager", "admin"}:
            db.add(SportGymMember(organization_id=club_id, user_id=user.id, role=role,
                                  is_active=active, permissions={"manage_bookings": False, "view_finances": False}))
        user_id = user.id
        await db.commit()
    client.cookies.set("access_token", create_access_token(user_id))
    page = await client.get(WORKSPACE + DETAIL)
    api = await client.get(base + "/manage")
    assert page.status_code == api.status_code == expected
    assert ('data-admin-workspace="true"' in page.text) == (expected == 200)
    if role in {"manager", "trainer"} and active:
        assert api.json()["role"] == role
        assert api.json()["permissions"]["view_finances"] is False
        assert (await client.get(base + "/manage/payment-journal")).status_code == 403


async def test_sport_dashboard_opens_sparta_workspace_from_one_or_multiple_clubs(client, db_session):
    _, club_id = await _sport_owner_panel(client, db_session, slug="sparta")
    dashboard = "/sport/business/dashboard"
    response = await client.get(dashboard)
    assert response.status_code == 303
    assert response.headers["location"] == WORKSPACE

    single_club_list = await client.get(dashboard + "?clubs=1")
    assert single_club_list.status_code == 200
    assert f'href="{WORKSPACE}"' in single_club_list.text

    async with db_session() as db:
        sparta = await db.get(SportOrganization, club_id)
        other = SportOrganization(slug="workspace-other-club", name="Другой клуб", city="Томск")
        db.add(other)
        await db.flush()
        db.add(SportGymMember(organization_id=other.id, user_id=sparta.creator_id, role="owner"))
        await db.commit()
    multiple_clubs = await client.get(dashboard)
    assert multiple_clubs.status_code == 200
    assert f'href="{WORKSPACE}"' in multiple_clubs.text
    assert 'href="/sport/workspace-other-club/admin"' in multiple_clubs.text
    other_admin = await client.get("/sport/workspace-other-club/admin")
    assert other_admin.status_code == 200
    assert "data-admin-workspace" not in other_admin.text


async def test_sparta_customer_routes_still_render_customer_modes(client, db_session):
    await _sport_owner_panel(client, db_session, slug="sparta")
    for path in ("", "/schedule?date=2026-12-12", "/book?kind=trial", "/buy?tariff=base", "/prices", "/account"):
        response = await client.get("/sport/sparta" + path)
        assert response.status_code == 200
        assert 'data-gym-slug="sparta"' in response.text
        assert "data-admin-workspace" not in response.text
        assert ('data-cabinet-return=' in response.text) == (path == "/account")
