"""Веб-вход с настоящим диспетчером maxapi и подставным транспортом бота."""
import asyncio
import hmac
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from maxapi.types.updates.message_created import MessageCreated
from sqlalchemy import select

from app import max_bot
from app.core.config import settings
from app.core.limiter import get_redis
from app.core.security import get_password_hash
from app.models.models import User
from app.services import max_login

BEAUTY = "https://staging.rrumi.ru"
SPORT = "https://sport-staging.rrumi.ru"
CLUB = "/sport/sparta/schedule?day=2&tag=a%2Bb&tag=b"
SALON = "/salons?service=1&city=Tomsk"
PHONE = "+79990004501"
OTHER_PHONE = "+79990004502"
CHAT = 88001
SENDER = 777
TOKEN = "max-login-test-signing-key"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "MAX_LOGIN_ENABLED", True)
    monkeypatch.setattr(settings, "MAX_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "MAX_BOT_USERNAME", "rumi_test_bot")
    monkeypatch.setattr(settings, "BEAUTY_HOST", urlsplit(BEAUTY).netloc)
    monkeypatch.setattr(settings, "SPORT_HOST", urlsplit(SPORT).netloc)
    monkeypatch.setattr(settings, "COOKIE_SECURE", True)


class FakeBot:
    me = None

    def __init__(self):
        self.commands = []
        self.sent = []
        self.dispatcher = None

    async def get_me(self):
        return SimpleNamespace(username="rumi_test_bot", first_name="Руми", user_id=1)

    async def set_my_commands(self, *commands):
        pass

    async def send_message(self, chat_id, text, attachments=None):
        self.sent.append((text, attachments))

    async def deliver(
        self, *, code=None, phone=None, owner=SENDER, signed=True, timestamp=2000, chat_type="dialog",
    ):
        sender = {"user_id": SENDER, "first_name": "Тест", "is_bot": False, "last_activity_time": 0}
        attachments = []
        if phone:
            vcard = f"BEGIN:VCARD\r\nVERSION:3.0\r\nTEL;TYPE=cell:{phone}\r\nFN:Тест\r\nEND:VCARD\r\n"
            attachments.append({"type": "contact", "payload": {
                "vcf_info": vcard,
                "max_info": {**sender, "user_id": owner},
                "hash": hmac.new(TOKEN.encode(), vcard.encode(), "sha256").hexdigest() if signed else "0" * 64,
            }})
        event = MessageCreated.model_validate({
            "timestamp": timestamp,
            "message": {
                "sender": sender,
                "recipient": {"chat_id": CHAT, "chat_type": chat_type},
                "timestamp": timestamp,
                "body": {"mid": "test", "seq": 0, "text": f"/login {code}" if code else None,
                         "attachments": attachments},
            },
            "bot": self,
        })
        await self.dispatcher.handle(event)


@pytest.fixture
async def bot(enabled, monkeypatch):
    bot = FakeBot()

    async def start_polling(dispatcher, instance):
        assert instance is bot
        await dispatcher.startup(instance)

    monkeypatch.setattr(max_bot, "Bot", lambda token: bot)
    monkeypatch.setattr(max_bot.Dispatcher, "start_polling", start_polling)
    await max_bot.main()
    return bot


def _path(host):
    return "/sport/login/max" if host == SPORT else "/login/max"


async def _start(client, *, host=BEAUTY, target=SALON, phone=PHONE):
    response = await client.post(host + _path(host) + "/start",
                                 data={"phone": phone, "redirect": target}, headers={"Origin": host})
    assert response.status_code == 200
    assert "cache-control" in response.headers and "no-store" in response.headers["cache-control"]
    assert 'href="https://max.ru/rumi_test_bot"' in response.text
    assert "https://max.ru/rumi_test_bot?" not in response.text
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-rumi-max-login-")
    assert all(part in cookie for part in ("HttpOnly", "SameSite=strict", "Secure"))
    assert "Domain=" not in cookie
    return re.search(r'name="code" value="([A-Za-z0-9_-]+)"', response.text).group(1)


async def _finish(client, code, *, host=BEAUTY, cancel=False, origin=None, redirect=""):
    return await client.post(host + _path(host) + "/finish", headers={"Origin": origin or host},
                             data={"code": code, "cancel": "1" if cancel else "0", "redirect": redirect})


async def _confirm(bot, code):
    await bot.deliver(code=code, timestamp=1000)
    assert "Поделиться контактом" in bot.sent[-1][0]
    assert bot.sent[-1][1][0].payload.buttons[0][0].type == "request_contact"
    await bot.deliver(phone=PHONE)
    assert "Продолжить вход" in bot.sent[-1][0]


async def _account(db_session, phone=PHONE, **fields):
    async with db_session() as db:
        user = User(phone=phone, hashed_password=get_password_hash("Testpass1"), **fields)
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user.id


async def test_max_button_requires_integration(client, enabled, monkeypatch):
    monkeypatch.setattr(settings, "MAX_LOGIN_ENABLED", False)
    assert "Войти через MAX" not in (await client.get(BEAUTY + "/login")).text
    assert (await client.get(BEAUTY + _path(BEAUTY))).status_code == 404

    monkeypatch.setattr(settings, "MAX_LOGIN_ENABLED", True)
    monkeypatch.setattr(settings, "MAX_BOT_TOKEN", "")
    assert "Войти через MAX" not in (await client.get(SPORT + "/sport/login")).text
    monkeypatch.setattr(settings, "MAX_BOT_TOKEN", TOKEN)
    for host in (BEAUTY, SPORT):
        response = await client.get(host + _path(host).removesuffix("/max"))
        assert "Войти через MAX" in response.text
        assert _path(host) in response.text


@pytest.mark.parametrize("host,target,linked", [(BEAUTY, SALON, True), (SPORT, CLUB, False)])
async def test_existing_account_returns_to_original_page_and_switches_direction(
    client, db_session, bot, host, target, linked,
):
    account_id = await _account(db_session, max_chat_id=CHAT if linked else None)
    if host == SPORT:
        legacy = await client.get(BEAUTY + "/sport/login", params={"redirect": target})
        assert legacy.headers["location"].startswith(SPORT + "/sport/login?")
    code = await _start(client, host=host, target=target)
    waiting = await _finish(client, code, host=host)
    assert "Подтвердите номер в чате" in waiting.text
    await _confirm(bot, code)

    response = await _finish(client, code, host=host)
    assert response.status_code == 303
    assert response.headers["location"] == target
    assert response.cookies.get("access_token")
    assert (await client.get(host + "/api/v1/users/me")).json()["id"] == account_id
    async with db_session() as db:
        assert (await db.get(User, account_id)).max_chat_id == (CHAT if linked else None)

    other, path = (SPORT, CLUB) if host == BEAUTY else (BEAUTY, "/directions/beauty")
    assert (await client.get(other + "/api/v1/users/me")).status_code == 401
    switched = await client.get(host + path, follow_redirects=True)
    assert str(switched.url) == other + (CLUB if other == SPORT else "/")
    assert (await client.get(other + "/api/v1/users/me")).json()["id"] == account_id


async def test_proof_bound_to_browser_host_and_origin(client, db_session, bot):
    await _account(db_session)
    code = await _start(client)
    await _confirm(bot, code)

    # Чужая вкладка получила код, но у неё нет cookie исходного браузера.
    async with httpx.AsyncClient(transport=client._transport) as other:
        for cancel in (False, True):
            response = await _finish(other, code, cancel=cancel)
            assert "max_expired" in response.headers["location"]
            assert not response.cookies

    forged_origin = await _finish(client, code, origin=SPORT)
    assert forged_origin.status_code == 403
    proof = client.cookies.get("__Host-rumi-max-login-beauty", domain=urlsplit(BEAUTY).netloc)
    wrong_host = await client.post(
        SPORT + "/login/max/finish", data={"code": code}, headers={"Origin": SPORT},
        cookies={"__Host-rumi-max-login-beauty": proof},
    )
    assert "max_expired" in wrong_host.headers["location"]
    assert not wrong_host.cookies

    # Оба запроса стартуют с одной cookie. Ровно один получает сессию.
    first, second = await asyncio.gather(_finish(client, code), _finish(client, code))
    assert sum(bool(r.cookies.get("access_token")) for r in (first, second)) == 1
    assert any("max_expired" in r.headers["location"] for r in (first, second))
    assert "max_expired" in (await _finish(client, code)).headers["location"]


@pytest.mark.parametrize("ending", ["cancel", "expire"])
async def test_cancelled_and_expired_requests_cannot_sign_in(client, db_session, bot, ending):
    await _account(db_session)
    code = await _start(client, host=SPORT, target=CLUB)
    if ending == "cancel":
        await _confirm(bot, code)
        cancelled = await _finish(client, code, host=SPORT, cancel=True)
        assert parse_qs(urlsplit(cancelled.headers["location"]).query) == {"redirect": [CLUB]}
    else:
        await bot.deliver(code=code, timestamp=1000)
        await get_redis().pexpire(max_login._key(code), 0)
        await bot.deliver(phone=PHONE)
        assert "устарел" in bot.sent[-1][0]
    expired = await _finish(client, code, host=SPORT)
    assert "max_expired" in expired.headers["location"]
    assert "access_token" not in client.cookies


async def test_max_expiration_leaves_safe_booking_target_for_another_method(client, bot):
    target = "/sport/sparta/book?sessionId=trial&date=2099-01-03"
    code = await _start(client, host=SPORT, target=target)
    await get_redis().expire(max_login._key(code), 0)
    expired = await _finish(client, code, host=SPORT, redirect=target)
    params = parse_qs(urlsplit(expired.headers["location"]).query)
    assert params == {"error": ["max_expired"], "redirect": [target]}
    form = await client.get(SPORT + expired.headers["location"])
    assert "Записаться на пробное без аккаунта" in form.text
    assert "/sport/register?redirect=" in form.text
    assert not client.cookies.get("access_token")

    unsafe = await _finish(client, code, host=SPORT, redirect="//evil.example")
    assert parse_qs(urlsplit(unsafe.headers["location"]).query)["redirect"] == ["/sport"]


@pytest.mark.parametrize("case,error", [
    ("missing", "max_no_account"), ("guest", "max_no_account"), ("inactive", "max_inactive"),
    ("foreign_chat", "max_conflict"), ("different_link", "max_conflict"), ("duplicate_link", "max_conflict"),
])
async def test_ineligible_account_does_not_create_merge_or_link(client, db_session, bot, case, error):
    if case != "missing":
        await _account(db_session, is_guest=case == "guest", is_active=case != "inactive",
                       max_chat_id={"different_link": CHAT + 1, "duplicate_link": CHAT}.get(case))
    if case in {"foreign_chat", "duplicate_link"}:
        await _account(db_session, OTHER_PHONE, max_chat_id=CHAT)

    async def snapshot():
        async with db_session() as db:
            return (await db.execute(
                select(User.id, User.phone, User.max_chat_id, User.is_guest, User.is_active).order_by(User.id)
            )).all()

    before = await snapshot()
    code = await _start(client)
    await _confirm(bot, code)
    response = await _finish(client, code)
    assert parse_qs(urlsplit(response.headers["location"]).query) == {"error": [error], "redirect": [SALON]}
    assert "access_token" not in client.cookies
    assert await snapshot() == before


async def test_bot_rejects_bad_signature_foreign_contact_and_old_event(client, db_session, bot):
    await _account(db_session)
    code = await _start(client)
    await bot.deliver(code=code, timestamp=1000, chat_type="chat")
    assert not bot.sent
    await bot.deliver(code=code, timestamp=1000)
    assert "Поделиться контактом" in bot.sent[-1][0]
    for fields, message in [
        ({"signed": False}, "с помощью кнопки"),
        ({"owner": SENDER + 1}, "с помощью кнопки"),
        ({"timestamp": 999}, "устарел"),
        ({"phone": OTHER_PHONE}, "отличается"),
    ]:
        await bot.deliver(**({"phone": PHONE} | fields))
        assert message in bot.sent[-1][0]
        waiting = await _finish(client, code)
        assert "Подтвердите номер в чате" in waiting.text

    await bot.deliver(phone=PHONE)
    assert (await _finish(client, code)).cookies.get("access_token")


@pytest.mark.parametrize("host,target,expected", [
    (BEAUTY, "/\\evil.example", "/"), (BEAUTY, "//evil.example", "/"),
    (SPORT, "/sport/%2e%2e/profile", "/sport"), (SPORT, "/profile", "/sport"),
])
async def test_unsafe_return_is_replaced(client, db_session, bot, host, target, expected):
    await _account(db_session)
    code = await _start(client, host=host, target=target)
    await _confirm(bot, code)
    assert (await _finish(client, code, host=host)).headers["location"] == expected
