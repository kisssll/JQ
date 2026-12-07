"""Переходы проверяются с обычной банкой cookie, раздельной для каждого хоста."""
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.config import settings
from tests.conftest import register_user
from tests.test_auth_vk import _mock_vk
from tests.test_auth_yandex import _mock_yandex

BEAUTY = "https://staging.rrumi.ru"
SPORT = "https://sport-staging.rrumi.ru"
CLUB = "/sport/sparta/schedule?day=2&tag=a%2Bb&tag=b"


async def _follow_vk_continue(client, response, target):
    assert response.status_code == 302
    assert response.headers["location"].startswith(BEAUTY + "/api/v1/auth/vk/continue?")
    bridge = await client.get(response.headers["location"])
    assert bridge.status_code == 200 and bridge.headers["cache-control"] == "no-store"
    assert 'name="referrer" content="origin"' in bridge.text
    link = re.search(r'id="vk-continue" href="([^"]+)"', bridge.text)
    assert link and 'window.location.replace' in bridge.text
    start = unescape(link[1])
    assert urlsplit(start).path == "/api/v1/auth/vk/start"
    assert parse_qs(urlsplit(start).query)["redirect"] == [target]
    seen = await client.get(BEAUTY + start, headers={"Referer": BEAUTY + "/"})
    assert seen.status_code == 302
    return seen


@pytest.fixture(autouse=True)
def hosts(monkeypatch):
    monkeypatch.setattr(settings, "BEAUTY_HOST", urlsplit(BEAUTY).netloc)
    monkeypatch.setattr(settings, "SPORT_HOST", urlsplit(SPORT).netloc)
    monkeypatch.setattr(settings, "COOKIE_SECURE", True)


async def test_old_guest_link_preserves_exact_target(client):
    response = await client.get(BEAUTY + CLUB)
    assert response.headers["location"] == SPORT + CLUB
    assert not response.cookies
    assert (await client.get("https://rrumi.ru/directions/start")).status_code == 404


@pytest.mark.parametrize(
    ("host", "path", "method"),
    [
        (BEAUTY, "/sport", "GET"),
        (SPORT, "/sport/", "GET"),
        (SPORT, "/sport/sparta/schedule", "GET"),
        (SPORT, "/sport/clubs", "HEAD"),
    ],
)
async def test_sport_maintenance_precedes_redirect_and_covers_sport_pages(
    client, monkeypatch, host, path, method
):
    monkeypatch.setattr(settings, "SPORT_MAINTENANCE_ENABLED", True)

    response = await client.request(method, host + path, follow_redirects=False)

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    if method == "GET":
        assert "Техническое обслуживание" in response.text
        assert 'href="/directions/beauty"' in response.text
    else:
        assert not response.content


async def test_sport_maintenance_preserves_beauty_api_static_and_logout(
    client, monkeypatch
):
    monkeypatch.setattr(settings, "SPORT_MAINTENANCE_ENABLED", True)

    assert (await client.get(BEAUTY + "/login")).status_code == 200
    assert (await client.get(SPORT + "/api/v1/users/me")).status_code == 401
    assert (await client.get(SPORT + "/static/images/rumi-sport-logo.svg")).status_code == 200

    logout_response = await client.get(SPORT + "/sport/logout", follow_redirects=False)
    assert logout_response.status_code == 302
    assert logout_response.headers["location"] == BEAUTY + "/directions/signed-out"


@pytest.mark.parametrize("source,other", [(BEAUTY, SPORT), (SPORT, BEAUTY)])
async def test_session_round_trip_and_logout(client, source, other):
    phone = "+79991113567"
    await register_user(client, phone)
    await client.post(source + "/api/v1/auth/login-web", data={"phone": phone, "password": "Testpass1"})
    for origin, dest in [(source, other), (other, source)]:
        path = CLUB if dest == SPORT else "/directions/beauty"
        response = await client.get(origin + path, follow_redirects=True)
        assert str(response.url) == dest + (CLUB if dest == SPORT else "/")
        assert (await client.get(dest + "/api/v1/users/me")).json()["phone"] == phone
        cookies = list(client.cookies.jar)
        assert all(c.secure and not c.domain_specified for c in cookies)
        assert not any(c.name.startswith("__Host-rumi-direction") for c in cookies)
    assert (await client.get("https://rrumi.ru/api/v1/users/me")).status_code == 401
    path = "/sport/logout" if source == SPORT else "/logout"
    response = await client.get(source + path)
    assert (await client.get(other + "/api/v1/users/me")).status_code == 401
    await client.get(response.headers["location"], follow_redirects=True)
    assert not list(client.cookies.jar)


@pytest.mark.parametrize("provider", ["vk", "yandex"])
async def test_provider_uses_registered_callback_and_returns_to_club(client, db_session, monkeypatch, provider):
    monkeypatch.setattr(settings, provider.upper() + "_OAUTH_ENABLED", True)
    if provider == "vk":
        await register_user(client, "+79991113568")
        client.cookies.clear()
        _mock_vk(monkeypatch, {"phone": "79991113568", "first_name": "Тест"})
    else:
        _mock_yandex(monkeypatch, {"default_phone": {"number": "79991113568"}})
    start = await client.get(SPORT + f"/api/v1/auth/{provider}/start", params={"redirect": CLUB})
    response = (await _follow_vk_continue(client, start, CLUB) if provider == "vk"
                else await client.get(start.headers["location"]))
    params = parse_qs(urlsplit(response.headers["location"]).query)
    callback = params["redirect_uri"][0]
    assert callback == BEAUTY + f"/api/v1/auth/{provider}/callback"
    response = await client.get(callback, params={"state": params["state"][0], "code": "test", "device_id": "test"},
                                follow_redirects=True)
    assert str(response.url) == SPORT + CLUB
    assert (await client.get(SPORT + "/api/v1/users/me")).json()["phone"] == "+79991113568"


@pytest.mark.parametrize("guest", [False, True])
async def test_vk_new_or_guest_client_completes_sparta_registration(client, db_session, monkeypatch, guest):
    from app.models.models import User
    from app.web.pages.legal import LEGAL_VERSION

    phone = "+79991113568"
    if guest:
        async with db_session() as db:
            user = User(phone=phone, hashed_password="unused", is_guest=True)
            db.add(user)
            await db.flush()
            guest_id = user.id
            await db.commit()
    monkeypatch.setattr(settings, "VK_OAUTH_ENABLED", True)
    _mock_vk(monkeypatch, {"phone": phone, "first_name": "Тест"})
    target = "/sport/sparta/book?sessionId=trial&date=2099-01-03"
    start = await client.get(SPORT + "/api/v1/auth/vk/start", params={"redirect": target})
    response = await _follow_vk_continue(client, start, target)
    params = parse_qs(urlsplit(response.headers["location"]).query)
    callback = params["redirect_uri"][0]
    assert callback == BEAUTY + "/api/v1/auth/vk/callback"
    registered = await client.get(callback, params={"state": params["state"][0], "code": "test", "device_id": "test"},
                                  follow_redirects=True)
    assert registered.url.path == "/sport/register"
    assert registered.url.params["redirect"] == target
    assert registered.url.params["error"] == "sparta_vk_signup"
    assert not client.cookies.get("access_token")

    otp = (await client.post(SPORT + "/api/v1/auth/register/send-code", json={"phone":phone})).json()
    response = await client.post(SPORT + "/api/v1/auth/register-web", headers={"Origin": SPORT}, data={
        "phone": phone, "password": "Testpass1", "last_name": "Тестов", "first_name": "Тест",
        "structured_name": "true", "no_patronymic": "true",
        "pd_consent": "1", "consent_version": LEGAL_VERSION, "request_id": otp["request_id"],
        "code": otp["dev_code"], "redirect": target, "auth_variant": "sport",
    })
    assert response.headers["location"] == target
    me = (await client.get(SPORT + "/api/v1/users/me")).json()
    assert me["phone"] == phone
    if guest:
        assert me["id"] == guest_id


async def test_vk_alias_starts_on_configured_host_and_expired_state_preserves_goal(client, monkeypatch):
    from app.core.limiter import get_redis

    monkeypatch.setattr(settings, "VK_OAUTH_ENABLED", True)
    initial = await client.get("https://sport-alias.test/api/v1/auth/vk/start", params={"redirect": CLUB})
    response = await _follow_vk_continue(client, initial, CLUB)
    params = parse_qs(urlsplit(response.headers["location"]).query)
    state = params["state"][0]
    await get_redis().expire(f"oauth:vk:{state}", 0)
    expired = await client.get(params["redirect_uri"][0], params={"state": state}, follow_redirects=True)
    assert str(expired.url).startswith(SPORT + "/sport/login?")
    assert expired.url.params["redirect"] == CLUB
    assert expired.url.params["error"] == "vk"
    assert not client.cookies.get("access_token")


async def test_vk_bridge_is_limited_to_beauty_and_safe_sport_targets(client, monkeypatch):
    monkeypatch.setattr(settings, "VK_OAUTH_ENABLED", True)
    path = "/api/v1/auth/vk/continue"
    assert (await client.get(SPORT + path)).status_code == 404
    response = await client.get(BEAUTY + path, params={"redirect": "//foreign.example/"})
    assert response.status_code == 200
    assert 'href="/api/v1/auth/vk/start?redirect=%2Fsport"' in response.text
    assert "foreign.example" not in response.text


async def test_grant_is_bound_to_browser_and_single_use(client):
    from app.core.security import create_access_token

    client.cookies.set("access_token", create_access_token(1), domain=urlsplit(BEAUTY).hostname)
    response = await client.get(SPORT + "/directions/start", params={"next": CLUB})
    proof = next(cookie for cookie in client.cookies.jar if cookie.name.startswith("__Host-"))
    response = await client.get(response.headers["location"])
    finish = response.headers["location"]
    client.cookies.delete(proof.name, domain=proof.domain)
    assert (await client.get(finish)).status_code == 400
    client.cookies.jar.set_cookie(proof)
    assert (await client.get(finish)).status_code == 400
    assert client.cookies.get("access_token", domain=urlsplit(SPORT).hostname) is None
