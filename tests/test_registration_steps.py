"""Раздельное подтверждение и регистрация, с Redis и запасной формой."""
import asyncio
import re
from urllib.parse import parse_qs
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.limiter import get_redis
from app.models.models import User, UserConsent
from app.services import otp, sms_provider
from app.web.pages.legal import LEGAL_VERSION


AUTH = "/api/v1/auth"
VERIFY = AUTH + "/register/verify-web"
PHONE = "+79995550123"
NEW_PHONE = "+79995550124"
TARGET = "/sport/sparta/book?sessionId=trial&date=2099-12-01"


async def _flow(client, path="/register", **params):
    response = await client.get(path, params=params)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    token = re.search(r'data-registration-flow="([\w-]+)"', response.text)[1]
    return {"X-Registration-Flow": token, "Origin": str(response.url.copy_with(path="", query=None)).rstrip("/")}


async def _start(client, headers, *, phone=PHONE, method="send-code"):
    response = await client.post(f"{AUTH}/register/{method}", json={"phone": phone}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _verify(client, headers, sent, code=None, phone=PHONE):
    entered = (sent.get("dev_code") or "") if code is None else code
    response = await client.post(VERIFY, headers=headers, json={
        "phone": phone, "request_id": sent["request_id"], "code": entered,
    })
    assert response.status_code == 200, response.text
    return response.json()["status"]


def _fields(sent, **extra):
    return {
        "phone": PHONE, "request_id": sent["request_id"], "password": "Testpass1",
        "password_confirmation": "Testpass1", "pd_consent": "1", "consent_version": LEGAL_VERSION, **extra,
    }


async def test_sms_steps_validate_before_password_and_keep_proof_on_form_errors(client, db_session):
    headers = await _flow(client, redirect="/salons?city=tomsk")
    sent = await _start(client, headers)
    fields = _fields(sent, redirect="/salons?city=tomsk")
    assert (await client.post(f"{AUTH}/register-web", headers=headers, data=fields)).json() == {"error": "bad_code"}
    assert await _verify(client, headers, sent, "") == "wrong_code"
    assert await _verify(client, headers, sent, "0000" if sent["dev_code"] != "0000" else "9999") == "wrong_code"
    before = await get_redis().pttl(otp._key(sent["request_id"]))
    assert await _verify(client, headers, sent) == "confirmed"
    assert 0 < await get_redis().pttl(otp._key(sent["request_id"])) <= before

    for changes, error in [
        ({"password_confirmation": "Other1pw"}, "password_mismatch"),
        ({"password": "weak", "password_confirmation": "weak"}, "weak_password"),
        ({"pd_consent": ""}, "no_consent"),
    ]:
        response = await client.post(f"{AUTH}/register-web", headers=headers, data={**fields, **changes})
        assert response.status_code == 422 and response.json() == {"error": error}
    accepted = await client.post(f"{AUTH}/register-web", headers=headers, data=fields)
    assert accepted.json() == {"redirect": "/salons?city=tomsk"}
    assert accepted.cookies.get("access_token")
    assert await _verify(client, headers, sent) == "expired"
    async with db_session() as db:
        user = await db.scalar(select(User).where(User.phone == PHONE))
        assert not user.full_name
        assert await db.scalar(select(UserConsent.id).where(UserConsent.user_id == user.id))


async def test_registration_proof_is_bound_to_attempt_phone_browser_tab_and_origin(client):
    origin = await _flow(client)
    other = await _flow(client)
    sent = await _start(client, origin)
    assert await _verify(client, other, sent) == "expired"
    assert await _verify(client, origin, sent, phone=NEW_PHONE) == "expired"
    wrong_origin = {**origin, "Origin": "https://unrelated.example"}
    request = {"phone": PHONE, "request_id": sent["request_id"], "code": sent["dev_code"]}
    assert (await client.post(VERIFY, headers=wrong_origin, json=request)).status_code == 403
    assert await _verify(client, origin, sent) == "confirmed"
    client.cookies.clear()
    await _flow(client)
    assert await _verify(client, origin, sent) == "expired"
    response = await client.post(f"{AUTH}/register-web", headers=origin, data=_fields(sent))
    assert response.json() == {"error": "bad_code"}


async def test_cancel_change_phone_expiry_and_legacy_replay(client, monkeypatch):
    headers = await _flow(client)
    sent = await _start(client, headers)
    assert await _verify(client, headers, sent) == "confirmed"
    assert (await client.delete(VERIFY, headers=headers)).json() == {"status": "cancelled"}
    assert await _verify(client, headers, sent) == "expired"
    second = await _start(client, headers, phone=NEW_PHONE)
    assert await _verify(client, headers, second, phone=NEW_PHONE) == "confirmed"
    await get_redis().expire(otp._key(second["request_id"]), 0)
    assert await _verify(client, headers, second, phone=NEW_PHONE) == "expired"
    third = await _start(client, headers)
    assert not await otp.verify_code(third["request_id"], third["dev_code"], PHONE)
    assert await _verify(client, headers, third) == "confirmed"
    monkeypatch.setattr(settings, "TG_VERIFY_ENABLED", True)
    monkeypatch.setattr(settings, "TG_BOT_USERNAME", "test_fixture_bot")
    await _start(client, headers, phone=NEW_PHONE, method="tg-start")
    assert await _verify(client, headers, third) == "expired"


@pytest.mark.parametrize("method,channel", [("max-start", "max"), ("tg-start", "telegram")])
async def test_messenger_contact_is_required_and_guest_is_upgraded_once(client, db_session, monkeypatch, method, channel):
    prefix = "TG" if channel == "telegram" else "MAX"
    monkeypatch.setattr(settings, f"{prefix}_VERIFY_ENABLED", True)
    monkeypatch.setattr(settings, f"{prefix}_BOT_USERNAME", "test_fixture_bot")
    monkeypatch.setattr(settings, f"{prefix}_BOT_TOKEN", "fixture-only")
    async with db_session() as db:
        guest = User(phone=PHONE, is_guest=True, hashed_password="unused")
        db.add(guest)
        await db.flush()
        guest_id = guest.id
        await db.commit()
    headers = await _flow(client, "/sport/register", redirect=TARGET)
    old = await _start(client, headers, method=method)
    assert await _verify(client, headers, old) == "pending"
    await client.delete(VERIFY, headers=headers)
    assert not await otp.confirm_messenger_contact(old["request_id"], otp._hash(PHONE), channel, 123)
    sent = await _start(client, headers, method=method)
    assert not await otp.confirm_messenger_contact(sent["request_id"], otp._hash(NEW_PHONE), channel, 123)
    assert await otp.confirm_messenger_contact(sent["request_id"], otp._hash(PHONE), channel, 123)
    assert await _verify(client, headers, sent) == "confirmed"
    fields = _fields(sent, redirect=TARGET, auth_variant="sport", structured_name="true",
                     last_name="Тестов", first_name="Тест", no_patronymic="true")
    responses = await asyncio.gather(*[
        client.post(f"{AUTH}/register-web", headers=headers, data=fields) for _ in range(2)
    ])
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert next(item for item in responses if item.is_success).json() == {"redirect": TARGET}
    async with db_session() as db:
        user = await db.get(User, guest_id)
        assert user.full_name == "Тестов Тест" and not user.is_guest
        assert getattr(user, "tg_chat_id" if prefix == "TG" else "max_chat_id") == 123


async def test_voice_code_verified_on_server(client, monkeypatch):
    def respond(request):
        assert parse_qs(request.content.decode())["call"] == ["1"]
        return httpx.Response(200, json={"id": 123, "cnt": 1, "code": "0186"})

    monkeypatch.setattr(settings, "SMS_MODE", "live")
    monkeypatch.setattr(settings, "OTP_METHOD", "flash_call")
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(sms_provider, "httpx", SimpleNamespace(
        AsyncClient=lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs),
    ))
    headers = await _flow(client)
    sent = await _start(client, headers)
    assert sent["delivery_method"] == "flash_call" and sent["dev_code"] is None
    assert await _verify(client, headers, sent, "1860") == "wrong_code"
    assert await _verify(client, headers, sent, "0186") == "confirmed"


async def test_sms_reserve_sends_phone_and_code_only_in_request_body(client, monkeypatch):
    def respond(request):
        if request.url.host == "smsc.ru":
            return httpx.Response(200, json={"error": "fixture", "error_code": 1})
        assert request.url.host == "sms.ru"
        body = parse_qs(request.content.decode())
        assert request.method == "POST" and not request.url.query
        assert body["to"] == [PHONE.lstrip("+")]
        code = body["msg"][0].split()[-1]
        result.append(code)
        return httpx.Response(200, json={"status": "OK"})

    result = []
    monkeypatch.setattr(settings, "SMS_MODE", "live")
    monkeypatch.setattr(settings, "OTP_METHOD", "sms")
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(sms_provider, "httpx", SimpleNamespace(
        AsyncClient=lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs),
    ))
    headers = await _flow(client)
    sent = await _start(client, headers)
    assert sent["dev_code"] is None and len(result) == 1
    assert await _verify(client, headers, sent, result[0]) == "confirmed"


async def test_classic_route_and_redirect_error_do_not_expose_phone(client):
    page = await client.get("/sport/register", params={"form": "classic", "redirect": TARGET})
    assert 'data-submit-lock' in page.text and 'data-registration-flow' not in page.text
    sent = await _start(client, {})
    response = await client.post(f"{AUTH}/register-web", data={
        **_fields(sent, redirect=TARGET, auth_variant="sport", full_name="Тест Тестов"),
        "classic": "1", "code": sent["dev_code"], "pd_consent": "",
    })
    assert PHONE[1:] not in response.headers["location"]
    assert parse_qs(httpx.URL(response.headers["location"]).query.decode()) == {
        "error": ["no_consent"], "form": ["classic"], "redirect": [TARGET],
    }


@pytest.mark.parametrize("path,params,required", [
    ("/register", {}, False),
    ("/sport/register", {}, False),
    ("/sport/register", {"redirect": TARGET}, True),
])
@pytest.mark.parametrize("classic", [False, True])
async def test_registration_renders_separate_name_fields(client, path, params, required, classic):
    page = await client.get(path, params={
        **params, **({"form": "classic"} if classic else {}),
        "full_name": "Тестова Анна Сергеевна",
    })
    for name, label, completion, value in (
        ("last_name", "Фамилия", "family-name", "Тестова"),
        ("first_name", "Имя", "given-name", "Анна"),
        ("patronymic", "Отчество", "additional-name", "Сергеевна"),
    ):
        assert f'<label for="{name}">{label}</label>' in page.text
        field = re.search(fr'<input id="{name}"[^>]+>', page.text)[0]
        assert f'autocomplete="{completion}"' in field and f'value="{value}"' in field
        assert (" required" in field) == (required and name != "patronymic")
    assert ('name="no_patronymic"' in page.text) == required
    assert 'name="full_name"' not in page.text


@pytest.mark.parametrize("classic", [False, True])
async def test_optional_structured_name_validated_before_otp_and_saved(client, db_session, classic):
    headers = {} if classic else await _flow(client)
    sent = await _start(client, headers)
    if not classic:
        assert await _verify(client, headers, sent) == "confirmed"
    fields = _fields(sent, redirect="/salons", structured_name="true", first_name=" Анна ")
    if classic:
        fields.update(classic="1", code=sent["dev_code"])
    response = await client.post(f"{AUTH}/register-web", headers=headers, data={
        **fields, "last_name": "Т" * 100, "patronymic": '"><Тест>',
    })
    assert response.status_code == 422
    if classic:
        assert "location" not in response.headers and response.headers["cache-control"] == "no-store"
        assert 'name="patronymic" value="&quot;&gt;&lt;Тест&gt;"' in response.text
        assert 'name="first_name" value=" Анна "' in response.text
        assert 'name="redirect" value="/salons"' in response.text
    else:
        assert response.json() == {"error": "bad_full_name"}
    saved = await client.post(f"{AUTH}/register-web", headers=headers, data=fields)
    if classic:
        assert saved.headers["location"] == "/salons"
    else:
        assert saved.json() == {"redirect": "/salons"}
    async with db_session() as db:
        user = await db.scalar(select(User).where(User.phone == PHONE))
        assert user.full_name == "Анна"
