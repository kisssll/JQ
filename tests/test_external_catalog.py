"""Приёмочные сценарии без обращений во ВКонтакте и Telegram."""

import asyncio
import hmac
import io
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from PIL import Image
from aiogram.types import Update
from sqlalchemy import func, select

from app.api.v1.endpoints import auth_vk
from app.core.config import settings
from app.core.security import create_access_token
from app.external_catalog_bot import deliver_digest, process_update
from app.models.external_catalog import ExternalBotDelivery, ExternalBotInput, ExternalCard, ExternalCardPhoto, ExternalEvent, ExternalGalleryPhoto, ExternalRequest
from app.models.models import Master, Salon, SalonMember, SalonModerationStatus, SalonRole, Service, User
from app.services import external_catalog as catalog
from app.services import external_catalog_gallery as gallery
from app.services import external_catalog_photos as photos
from app.services import external_catalog_telegram as tg
from app.web import external_catalog_telegram as mini
from app.web.pages.salons import SalonQuery, _load_page
from scripts.lead_finder_catalog_push import payload

pytestmark = pytest.mark.asyncio

FIRST_VK = 9_000_000_000_000_000_001
IMPORT = "/api/v1/external-catalog/import"
MOD = "/external/moderation"
PHONE_BASE = 79992043000


def candidate(vk_id=FIRST_VK, **overrides):
    return {
        "kind": "person", "vk_id": vk_id, "name": "Вымышленная студия Линия",
        "city": "Томск", "category": "strizhki", "announced_on": "2026-01-05",
        "description": "Работает со стрижками и укладками.", "synthetic": True,
    } | overrides


def auth(user_id, **kwargs):
    return {"Authorization": f"Bearer {create_access_token(user_id, **kwargs)}"}


@pytest.fixture
async def pilot(db_session, monkeypatch):
    for name, value in {
        "EXTERNAL_CATALOG_ENABLED": True, "EXTERNAL_CATALOG_ALLOW_REAL": False,
        "EXTERNAL_CATALOG_IMPORT_KEY": "test-key", "EXTERNAL_CATALOG_DIGEST_HOUR": 9,
        "YANDEX_METRIKA_ID": "111222", "COOKIE_SECURE": False,
    }.items():
        monkeypatch.setattr(settings, name, value)
    async with db_session() as db:
        users = [
            User(phone=f"+{PHONE_BASE + index}", hashed_password="test-hash", full_name=name,
                 vk_user_id=FIRST_VK if index == 2 else None)
            for index, name in enumerate(("Модератор А", "Модератор Д", "Вымышленный владелец", "Посторонний"))
        ]
        db.add_all(users)
        await db.commit()
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_MODERATORS", {101: users[0].id, 102: users[1].id})
    return users


async def imported(client, *values):
    response = await client.post(IMPORT, json=list(values) or [candidate()],
                                 headers={"X-External-Import-Key": "test-key"})
    assert response.status_code == 200, response.text
    return response.json()


async def decide(client, user, card_id, action, version, **data):
    return await client.post(f"{MOD}/{card_id}/{action}", headers=auth(user.id), data={
        "version": version, "basis": "Проверено вымышленное объявление", "source_checked": "1",
    } | data)


async def test_import_idempotent_and_concurrent_publish(client, db_session, pilot):
    a, d, _, stranger = pilot
    assert (await client.post(IMPORT, json=[candidate()])).status_code == 403
    assert (await client.post(IMPORT, json=[candidate(phone="+70000000000")],
                              headers={"X-External-Import-Key": "test-key"})).status_code == 422
    assert (await client.post(IMPORT, json=[candidate(100, synthetic=False)],
                              headers={"X-External-Import-Key": "test-key"})).status_code == 403
    [first] = await imported(client)
    assert first["result"] == "created"
    [repeat] = await imported(client)
    assert repeat["id"] == first["id"] and repeat["result"] == "unchanged"
    [update] = await imported(client, candidate(name="Вымышленная студия Аврора"))
    card_id = first["id"]
    assert update == {"id": card_id, "status": "draft", "result": "updated"}
    assert "Аврора" not in (await client.get("/salons")).text
    assert (await client.get(MOD, headers=auth(stranger.id))).status_code == 403
    assert (await decide(client, stranger, card_id, "publish", 2)).status_code == 403
    assert (await decide(client, a, card_id, "publish", 2, source_checked="")).status_code == 422
    for user in (a, d):
        queue = await client.get(MOD, headers=auth(user.id))
        assert "Аврора" in queue.text and "ym-counter" not in queue.text

    responses = await asyncio.gather(*(decide(client, u, card_id, "publish", 2) for u in (a, d)))
    assert sorted(r.status_code for r in responses) == [303, 409]
    assert "Статус: Опубликован" in next(r.text for r in responses if r.status_code == 409)
    async with db_session() as db:
        events = (await db.scalars(select(ExternalEvent).where(ExternalEvent.action == "publish"))).all()
        assert len(events) == 1 and events[0].actor_id in {a.id, d.id}
        assert events[0].basis == "Проверено вымышленное объявление"
    catalog_page = await client.get("/salons?city=Томск&category=strizhki&q=Аврора")
    assert catalog_page.status_code == 200 and "Аврора" in catalog_page.text
    assert "Профиль не подтверждён" in catalog_page.text
    assert "Это мой профиль" in catalog_page.text and "Запросить снятие" in catalog_page.text
    assert "Вымышленное объявление" in (await client.get(f"/external/{card_id}/source")).text


async def oauth(client, monkeypatch, profile, path, *, drop_state_cookie=False):
    monkeypatch.setattr(settings, "VK_OAUTH_ENABLED", True)
    monkeypatch.setattr(settings, "VK_CLIENT_ID", "123")

    async def exchange(*_):
        return "mock-oauth"

    async def fetch(_):
        return profile

    monkeypatch.setattr(auth_vk, "_exchange_code", exchange)
    monkeypatch.setattr(auth_vk, "_fetch_profile", fetch)
    start = await client.get("/api/v1/auth/vk/start", params={"redirect": path})
    assert start.is_redirect
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    if drop_state_cookie:
        client.cookies.clear()
    response = await client.get("/api/v1/auth/vk/callback", params={"state": state, "code": "x", "device_id": "d"})
    assert response.headers["location"] == path
    return response


async def test_fresh_vk_owner_edit_remove_and_tombstone(client, monkeypatch, db_session, pilot):
    a, _, owner, stranger = pilot
    [item] = await imported(client)
    card_id = item["id"]
    root = f"/external/{card_id}"
    assert (await decide(client, a, card_id, "publish", 1)).status_code == 303
    # Значение, которое мог заполнить бот, не доказывает свежий вход.
    response = await client.post(root + "/claim", headers=auth(owner.id), data={"basis": "Проверьте мой профиль"})
    assert "Обращение принято" in response.text

    await oauth(client, monkeypatch, {"user_id": FIRST_VK + 75, "phone": stranger.phone}, root + "/claim")
    assert "VK ID из входа не совпал" in (await client.get(root + "/claim")).text
    assert (await client.get(root + "/edit")).status_code == 404

    await oauth(client, monkeypatch, {"user_id": FIRST_VK, "phone": owner.phone}, root + "/claim",
                drop_state_cookie=True)
    assert "Подтвердить профиль ВКонтакте" not in (await client.get(root + "/claim")).text
    await oauth(client, monkeypatch, {"user_id": FIRST_VK, "phone": owner.phone}, root + "/claim")
    response = await client.post(root + "/claim")
    assert response.status_code == 303 and response.headers["location"] == root + "/edit"
    assert "Редактировать профиль" in (await client.get(root + "/edit")).text
    async with db_session() as db:
        card = await db.get(ExternalCard, card_id)
        assert card.owner_id == owner.id
        assert await db.scalar(select(ExternalRequest.decision)) == "approved"
    copy = {k: v for k, v in candidate(name="Вымышленная студия Ветер").items() if k in catalog.CardCopy.model_fields}
    response = await client.post(root + "/edit", data=copy | {"version": card.version})
    assert response.status_code == 303, response.text
    assert "Ветер" in (await client.get(root)).text
    assert "Карточка снята" in (await client.post(root + "/removal")).text
    [repeat] = await imported(client, candidate(name="Вымышленная студия Град"))
    assert repeat == {"id": card_id, "status": "removed", "result": "unchanged"}
    assert "Ветер" not in (await client.get("/salons")).text
    assert (await client.get(root)).status_code == 404


async def test_manual_claim_dispute_and_shared_comments(client, db_session, pilot):
    a, d, owner, stranger = pilot
    [item] = await imported(client, candidate(kind="organization"))
    card_id = item["id"]
    root = f"/external/{card_id}"
    assert (await decide(client, a, card_id, "publish", 1)).status_code == 303
    assert (await decide(client, a, card_id, "comment", 2, basis="Запросил подтверждение полномочий")).status_code == 303
    assert "Запросил подтверждение полномочий" in (await client.get(f"{MOD}/{card_id}", headers=auth(d.id))).text
    claim = await client.post(root + "/claim",
                              headers=auth(owner.id, vk_oauth_id=FIRST_VK),
                              data={"basis": "Руководитель вымышленной организации"})
    assert "Обращение принято" in claim.text
    async with db_session() as db:
        ticket = await db.scalar(select(ExternalRequest.id).where(ExternalRequest.kind == "claim"))
        assert (await db.get(ExternalCard, card_id)).owner_id is None
    assert (await decide(client, d, card_id, "resolve", 3, ticket_id=ticket, decision="approved")).status_code == 303
    assert (await client.get(root + "/edit", headers=auth(owner.id))).status_code == 200
    report = await client.post(root + "/removal", headers=auth(stranger.id),
                               data={"basis": "Проверьте право на публикацию"})
    assert "Обращение принято" in report.text
    assert (await decide(client, a, card_id, "hide", 5)).status_code == 303
    assert (await client.get(root)).status_code == 404
    assert (await decide(client, d, card_id, "publish", 6)).status_code == 409
    assert "Карточка снята" in (await client.post(root + "/removal", headers=auth(owner.id))).text


class TelegramAPI:
    id = 777

    def __init__(self):
        self.sent = []
        self.edited = []
        self.answered = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=self.prompt_id)

    @property
    def prompt_id(self):
        return 1000 + len(self.sent)

    async def edit_message_text(self, text, **kwargs):
        self.edited.append((kwargs["chat_id"], text, kwargs))

    async def edit_message_media(self, media, **kwargs):
        self.edited.append((kwargs["chat_id"], media.caption, kwargs | {"photo": media.media.data}))

    async def send_photo(self, chat_id, photo, *, caption, **kwargs):
        return await self.send_message(chat_id, caption, **kwargs, photo=photo.data)

    async def edit_message_reply_markup(self, **kwargs):
        return None

    async def download(self, attachment, *, destination, timeout):
        destination.write(self.incoming_file)

    async def answer_callback_query(self, callback_query_id, **kwargs):
        self.answered.append(kwargs)


def update(update_id, sender, value, *, command=False, chat_id=None, chat_type="private", reply_to=None):
    user = {"id": sender, "is_bot": False, "first_name": "Вымышленный"}
    message = {"message_id": 1, "date": 1770000000, "from": user,
               "chat": {"id": chat_id or sender, "type": chat_type}, "text": value if command else "Очередь"}
    if reply_to is not None:
        message["reply_to_message"] = {**message, "message_id": reply_to, "text": "Запрос ввода"}
    inner = {"message": message} if command else {"callback_query": {
        "id": str(update_id), "from": user, "message": message, "chat_instance": "fake", "data": value,
    }}
    return Update.model_validate({"update_id": update_id} | inner)


def callback_values(markup):
    return {b.callback_data for row in markup.inline_keyboard for b in row}


async def test_bot_resume_digest_replay_stale_and_access(client, db_session, pilot):
    a, d, _, _ = pilot
    rows = await imported(client, candidate(), candidate(FIRST_VK + 1, announced_on="2026-01-04"))
    first, second = [row["id"] for row in rows]
    bot = TelegramAPI()
    now = datetime(2026, 12, 4, 9, tzinfo=timezone.utc)
    await deliver_digest(bot, now, db_session)
    assert {sent[0] for sent in bot.sent} == {101, 102}
    restarted = TelegramAPI()
    await deliver_digest(restarted, now, db_session)
    assert not restarted.sent
    async with db_session() as db:
        assert await db.scalar(select(func.count()).select_from(ExternalBotDelivery)) == 2
    await process_update(restarted, update(1, 101, "/status", command=True), db_session)
    assert "Карточек к проверке: 2" in restarted.sent[0][1]
    await process_update(restarted, update(2, 101, "start"), db_session)
    actions = callback_values(restarted.edited[-1][2]["reply_markup"])
    assert {f"do:{first}:1:skip", f"do:{first}:1:publish"} <= actions
    await process_update(restarted, update(3, 104, f"do:{first}:1:skip"), db_session)
    assert restarted.answered[-1]["text"] == "Доступ закрыт"
    await process_update(restarted, update(4, 101, f"do:{first}:1:skip", chat_id=102), db_session)
    assert restarted.answered[-1]["text"] == "Доступ закрыт"
    await process_update(restarted, update(5, 101, "continue"), db_session)
    markup = restarted.edited[-1][2]["reply_markup"]
    assert f"do:{first}:1:publish" in callback_values(markup)
    assert "Вымышленная студия" not in restarted.edited[-1][1] and "vk.com" not in str(markup)
    assert f"do:{first}:1:publish" in callback_values((await _other_markup(restarted, db_session, 6)))
    await process_update(restarted, update(7, 101, f"do:{first}:1:publish"), db_session)
    assert f"reason:{first}:1:consent" in callback_values(restarted.edited[-1][2]["reply_markup"])
    event = update(8, 101, f"reason:{first}:1:consent")
    await process_update(restarted, event, db_session)
    await process_update(restarted, event, db_session)
    assert "Опубликован" in restarted.edited[-1][1]
    assert sum(1 for entry in restarted.edited if "Опубликован" in entry[1]) == 1
    await process_update(restarted, update(9, 102, f"do:{first}:1:skip"), db_session)
    assert "Опубликован" in restarted.edited[-1][1]
    await process_update(restarted, update(10, 102, f"next:{first}"), db_session)
    assert f"Черновик №{second}" in restarted.edited[-1][1]
    async with db_session() as db:
        event = await db.scalar(select(ExternalEvent).where(ExternalEvent.action == "publish"))
        assert (event.actor_id, event.channel, event.version) == (a.id, "telegram", 2)
        assert event.basis == "Источник проверен. Получено согласие владельца на публикацию."
        assert await db.scalar(select(func.count()).select_from(ExternalEvent).where(
            ExternalEvent.action == "publish",
        )) == 1


async def _other_markup(bot, db_session, update_id):
    await process_update(bot, update(update_id, 102, "start"), db_session)
    return bot.edited[-1][2]["reply_markup"]


async def test_catalog_booking_priority_filters_and_pagination(client, db_session, pilot):
    a, _, owner, stranger = pilot
    rows = await imported(client, candidate(), candidate(FIRST_VK + 1, name="Вымышленный салон Линия"),
                          candidate(FIRST_VK + 2, city="Новосибирск", category="boroda"))
    first, second, third = [r["id"] for r in rows]
    for card_id in (first, second, third):
        assert (await decide(client, a, card_id, "publish", 1)).status_code == 303
    async with db_session() as db:
        salon = Salon(name="Вымышленный салон Руми", city="Томск", address="Тест, 1", creator_id=owner.id,
                      phone="+70000000992", latitude=56.0, longitude=84.0,
                      moderation_status=SalonModerationStatus.APPROVED,
                      working_hours=json.dumps({day: "10:00-20:00" for day in ("mon", "tue", "wed", "thu", "fri")}))
        db.add(salon)
        await db.flush()
        db.add(SalonMember(salon_id=salon.id, user_id=owner.id, role=SalonRole.OWNER,
                           is_creator=True, permissions={}))
        master = Master(user_id=owner.id, salon_id=salon.id, specialization="Парикмахер")
        db.add(master)
        await db.flush()
        db.add(Service(master_id=master.id, name="Стрижка", price=100, duration_minutes=30, category="strizhki"))
        card = await db.get(ExternalCard, second)
        card.owner_id = owner.id
        await db.commit()
    root = f"/external/{second}"
    assert (await client.post(root + "/edit/booking", data={"version": 2, "salon_id": salon.id},
                              headers=auth(stranger.id))).status_code == 404
    linked = await client.post(root + "/edit/booking", data={"version": 2, "salon_id": salon.id},
                               headers=auth(owner.id))
    assert linked.status_code == 303, linked.text
    async with db_session() as db:
        results, more = await _load_page(db, SalonQuery(city="Томск", categories=["strizhki"], limit=1, include_external=True))
        assert more and [(r["id"], r["can_book"]) for r in results] == [(second, True)]
        results, more = await _load_page(db, SalonQuery(city="Томск", categories=["strizhki"],
                                                      limit=1, offset=1, include_external=True))
        assert not more and [r["id"] for r in results] == [first]
    response = await client.get("/salons?partial=1&city=Томск&category=strizhki")
    assert response.status_code == 200 and f"/salons/{salon.id}#booking" in response.text
    assert "Аврора" not in response.text and "Вымышленный салон Руми" not in response.text
    assert "Новосибирск" not in response.text
    assert f"/external/{third}/source" in (await client.get("/salons?category=boroda")).text
    assert "Вымышленная студия" not in (await client.get("/salons?promo=1")).text


async def test_lead_finder_handoff_strips_private_fields():
    import sqlite3

    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE leads (id integer primary key, facts text)")
        db.execute("INSERT INTO leads VALUES (1, ?)", (json.dumps({
            "owner_id": -123, "name": "Салон Вымысел", "city": "Кемерово",
            "post_date": "2026-01-01", "post_url": "https://vk.com/wall-999_1?from=feed",
            "phone": "+00000000000", "first_name": "Вымысел", "contact_via": "phone",
        }),))
        [item] = payload(db, [{"id": 1, "category": "ukladka", "description": "Укладка и вечерние причёски."}])
    assert item == {
        "kind": "organization", "vk_id": 123, "name": "Салон Вымысел", "city": "Кемерово",
        "category": "ukladka", "announced_on": "2026-01-01", "description": "Укладка и вечерние причёски.",
        "source_post": "wall-999_1", "synthetic": False,
    }


def signed_init(sender, *, age=0, token=None):
    token = token or settings.EXTERNAL_CATALOG_BOT_TOKEN
    values = {"auth_date": str(int(tg.utcnow().timestamp()) - age), "user": json.dumps({"id": sender})}
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    key = hmac.digest(b"WebAppData", token.encode(), "sha256")
    return urlencode(values | {"hash": hmac.digest(key, check.encode(), "sha256").hex()})


def mini_grant(markup, label):
    button = next(b for row in markup.inline_keyboard for b in row if b.text == label)
    return parse_qs(urlsplit(button.web_app.url).query)["grant"][0]


async def mini_call(client, grant, sender, *, age=0, token=None, **extra):
    return await client.post("/external/tg/data", json={
        "grant": grant, "init_data": signed_init(sender, age=age, token=token), **extra,
    })


async def test_bot_field_input_cancel_validation_and_stale(client, db_session, pilot):
    a, d, _, _ = pilot
    [item] = await imported(client)
    c = item["id"]
    bot = TelegramAPI()

    async def press(i, who, callback_data):
        await process_update(bot, update(i, who, callback_data), db_session)

    async def send(i, who, value, prompt_id):
        await process_update(bot, update(i, who, value, command=True, reply_to=prompt_id), db_session)

    await press(1, 101, "start")
    await press(2, 101, f"edit:{c}:1")
    assert f"field:{c}:1:city" in callback_values(bot.edited[-1][2]["reply_markup"])
    await press(3, 101, f"field:{c}:1:city")
    first_prompt_id = bot.prompt_id
    cancel = next(iter(callback_values(bot.sent[-1][2]["reply_markup"])))
    await send(4, 101, "Новосибирск", first_prompt_id - 1)
    assert "Ответьте на сообщение" in bot.sent[-1][1]
    await send(5, 101, "Вымышленный город", first_prompt_id)
    assert "Проверьте значение" in bot.sent[-1][1]
    await press(6, 101, cancel)
    await send(7, 101, "Новосибирск", first_prompt_id)
    async with db_session() as db:
        assert (await db.get(ExternalCard, c)).city == "Томск"

    await press(8, 101, f"field:{c}:1:city")
    prompt_a = bot.prompt_id
    await press(9, 102, "start")
    await press(10, 102, f"field:{c}:1:description")
    prompt_d = bot.prompt_id
    await send(11, 101, "Новосибирск", prompt_a)
    assert "Новосибирск" in bot.sent[-1][1]
    await send(12, 102, "Описание из устаревшего ввода", prompt_d)
    assert "Данные изменились" in bot.sent[-1][1]
    assert "Новосибирск" in bot.sent[-1][1]

    await press(13, 101, f"field:{c}:2:category")
    prompt = bot.prompt_id
    async with db_session() as db:
        row = await db.get(ExternalBotInput, a.id)
        row.expires_at = tg.utcnow() - timedelta(seconds=1)
        await db.commit()
    await send(14, 101, "Окрашивание", prompt)
    assert "Время ввода истекло" in bot.sent[-1][1]
    async with db_session() as db:
        card = await db.get(ExternalCard, c)
        assert card.version == 2 and card.announced_on.isoformat() == "2026-01-05"
        assert card.description == candidate()["description"]
        assert await db.get(ExternalBotInput, d.id) is None


async def test_protected_name_preview_original_and_init_data(client, db_session, pilot, monkeypatch):
    a, d, _, stranger = pilot
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_BOT_TOKEN", "777:test-stage-token")
    refreshed = []

    async def fake_refresh(db, user, card, sender, message_id):
        refreshed.append((user.id, card.id, sender, message_id))
        return True

    monkeypatch.setattr(mini, "refresh_name_message", fake_refresh)
    [item] = await imported(client)
    c = item["id"]
    preview_path = f"{MOD}/{c}/preview"
    preview = await client.get(preview_path, headers=auth(a.id))
    assert preview.status_code == 200 and candidate()["name"] in preview.text
    assert "ym-counter" not in preview.text and 'href="/external/' not in preview.text
    assert (await client.get(preview_path, headers=auth(stranger.id))).status_code == 403
    assert (await client.get(preview_path)).status_code == 303
    shell = await client.get("/external/tg")
    assert shell.status_code == 200 and "frame-ancestors https://web.telegram.org" in shell.headers["content-security-policy"]
    assert "X-Frame-Options" not in shell.headers and "sendData" not in shell.text
    assert candidate()["name"] not in shell.text

    bot = TelegramAPI()
    await process_update(bot, update(1, 101, "start"), db_session)
    grant = mini_grant(bot.edited[-1][2]["reply_markup"], "Открыть оригинал в VK")
    source = await mini_call(client, grant, 101)
    assert source.status_code == 200 and source.json()["title"] == "Вымышленное объявление"
    await process_update(bot, update(2, 101, f"field:{c}:1:name"), db_session)
    form = bot.edited[-1][2]["reply_markup"]
    grant = mini_grant(form, "Открыть поле")
    assert candidate()["name"] not in str(form) and candidate()["name"] not in bot.edited[-1][1]
    assert (await mini_call(client, grant, 102)).status_code == 403
    assert (await mini_call(client, grant, 104)).status_code == 403
    assert (await mini_call(client, grant, 101, age=301)).status_code == 403
    assert (await mini_call(client, grant, 101, token="777:forged")).status_code == 403
    assert (await mini_call(client, grant + "bad", 101)).status_code == 403
    assert (await mini_call(client, grant, 101)).json()["name"] == candidate()["name"]
    assert (await mini_call(client, grant, 101, value="Звоните +70000000000")).status_code == 422
    new_name = "Вымышленная студия Аврора"
    response = await mini_call(client, grant, 101, value=new_name)
    assert response.status_code == 200 and "сохранено" in response.json()["message"]
    assert refreshed == [(a.id, c, 101, 1)]
    assert (await mini_call(client, grant, 101, value="Повторная правка")).status_code == 409
    assert new_name in (await client.get(preview_path, headers=auth(d.id))).text
    async with db_session() as db:
        card = await db.get(ExternalCard, c)
        assert (card.name, card.vk_id, card.version) == (new_name, FIRST_VK, 2)
        event = await db.scalar(select(ExternalEvent).where(ExternalEvent.action == "edit"))
        assert (event.channel, event.actor_id, event.version) == ("telegram", a.id, 2)


async def test_publish_custom_reason_and_resolve_requests_in_bot(client, db_session, pilot, monkeypatch):
    a, _, owner, stranger = pilot
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_BOT_TOKEN", "777:test-stage-token")
    [item] = await imported(client, candidate(kind="organization"))
    c = item["id"]
    bot = TelegramAPI()
    offset = 0

    async def press(data):
        nonlocal offset
        offset += 1
        await process_update(bot, update(offset, 101, data), db_session)

    async def send(raw):
        nonlocal offset
        offset += 1
        await process_update(bot, update(offset, 101, raw, command=True, reply_to=bot.prompt_id), db_session)

    await press("start")
    await press(f"do:{c}:1:publish")
    await press(f"reason:{c}:1:other")
    basis = "Письменное согласие владельца проверено."
    await send(basis)
    assert "Опубликован" in bot.sent[-1][1] and basis not in bot.sent[-1][1]
    assert "Обращение принято" in (await client.post(f"/external/{c}/claim", headers=auth(owner.id),
                                                      data={"basis": "Проверяемое основание вымышленного владельца"})).text
    await press(f"refresh:{c}")
    async with db_session() as db:
        claim = await db.scalar(select(ExternalRequest.id).where(ExternalRequest.kind == "claim"))
    await press(f"ticket:{c}:3:{claim}")
    markup = bot.edited[-1][2]["reply_markup"]
    grant = mini_grant(markup, "Посмотреть заявку")
    assert "Проверяемое основание" not in bot.edited[-1][1] and "Проверяемое основание" not in str(markup)
    assert "Проверяемое основание" in (await mini_call(client, grant, 101)).json()["details"]
    await press(f"answer:{c}:3:{claim}:approved")
    await send("Полномочия владельца вымышленной организации проверены.")
    assert "Решение по обращению сохранено" in bot.sent[-1][1]
    assert "Обращение принято" in (await client.post(f"/external/{c}/removal", headers=auth(stranger.id),
                                                      data={"basis": "Обращение о спорной публикации"})).text
    await press(f"do:{c}:5:hide")
    await send("Спорное размещение до окончания проверки.")
    assert "Скрыт" in bot.sent[-1][1] and (await client.get(f"/external/{c}")).status_code == 404
    async with db_session() as db:
        removal = await db.scalar(select(ExternalRequest.id).where(ExternalRequest.kind == "removal"))
    await press(f"answer:{c}:6:{removal}:approved")
    await send("Основание для снятия проверено.")
    assert "Снят" in bot.sent[-1][1]
    [repeat] = await imported(client, candidate(kind="organization", name="Новое имя из импорта"))
    assert repeat["status"] == "removed"
    async with db_session() as db:
        events = (await db.scalars(select(ExternalEvent).where(ExternalEvent.actor_id == a.id))).all()
        assert {event.action for event in events} >= {"publish", "claim_approved", "hide", "removal_approved", "remove"}
        assert all(event.channel == "telegram" for event in events)
        assert next(event.basis for event in events if event.action == "publish") == basis


async def test_vk_catalog_and_bot_link_to_same_profile(client, db_session, pilot, monkeypatch):
    a, _, owner, _ = pilot
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_BOT_TOKEN", "777:test-stage-token")
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_ALLOW_REAL", True)
    ids = await imported(client, candidate(341, kind="organization", synthetic=False, source_post="wall-234_7"),
                         candidate(101, synthetic=False, vk_kind="community"), candidate(101, synthetic=False))
    expected_links = ["https://vk.com/club101", "https://vk.com/club341", "https://vk.com/id101"]
    async with db_session() as db:
        signed = []
        for entry in ids:
            card = await db.get(ExternalCard, entry["id"])
            signed.append(parse_qs(urlsplit(tg.mini_url(card, a.id, "source")).query)["grant"][0])
    for entry, grant, expected in zip(ids, signed, expected_links, strict=True):
        response = await mini_call(client, grant, 101)
        assert [link["url"] for link in response.json()["links"]] == [expected]
        assert (await decide(client, a, entry["id"], "publish", 1)).status_code == 303
        public = await client.get(f"/external/{entry['id']}/source")
        assert public.status_code == 302 and public.headers["location"] == expected
    community_master = ids[0]["id"]
    async with db_session() as db:
        assert await catalog.request_card(db, owner, community_master, "claim", "Проверка полномочий", vk_id=101) == "queued"
        assert (await db.get(ExternalCard, community_master)).owner_id is None


def image_bytes(color):
    data = io.BytesIO()
    Image.new("RGB", (192, 96), color).save(data, format="PNG")
    return data.getvalue()


@pytest.mark.parametrize(("cover", "expected"), [("valid", "cover"), ("invalid", "avatar"), ("absent", None)])
async def test_vk_photo_prefers_cover_and_falls_back_to_avatar(cover, expected):
    items = {
        "/large": image_bytes("blue") if cover == "valid" else b"Invalid image",
        "/avatar": image_bytes("green"),
    }
    visits = []

    def fixture(request):
        visits.append((request.url.host, request.url.path))
        if request.url.host == "api.vk.com":
            assert request.method == "POST"
            assert parse_qs(request.content.decode())["group_id"] == ["341"]
            group = {"id": 341}
            if cover != "absent":
                group.update({
                    "cover": {"enabled": 1, "images": [
                        {"url": "https://sun.example.userapi.com/small", "width": 100},
                        {"url": "https://sun.example.userapi.com/large", "width": 400},
                    ]},
                    "photo_200": "https://sun.example.userapi.com/avatar",
                })
            return httpx.Response(200, json={"response": {"groups": [group]}})
        return httpx.Response(200, content=items.get(request.url.path, b""))

    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as http:
        result = await photos.vk_photo(http, 341, "synthetic-token")
        if expected is None:
            assert result is None and len(visits) == 1
        else:
            assert result[0] == expected and result[1].startswith(b"\xff\xd8")
            assert visits[1][1] == "/large"
            assert (visits[-1][1] == "/avatar") == (expected == "avatar")
        assert await photos.download_vk_image(http, "https://127.0.0.1/image.jpg") is None


async def test_moderator_photo_replacement_is_used_and_can_be_removed(client, db_session, pilot):
    a, _, owner, stranger = pilot
    [item] = await imported(client, candidate(kind="organization", name="Вымышленный салон Ива"))
    cid = item["id"]
    cover = photos.normalize_photo(image_bytes("blue"))
    replacement = photos.normalize_photo(image_bytes("red"))
    async with db_session() as db:
        db.add(ExternalCardPhoto(card_id=cid, origin="cover", jpeg=cover))
        await db.commit()
    bot = TelegramAPI()
    bot.incoming_file = image_bytes("red")
    await process_update(bot, update(1, 101, "start"), db_session)
    _, caption, options = bot.edited[-1]
    assert options["photo"] == cover
    for visible in ("Вымышленный салон Ива", "Томск", "Стрижки", "Работает со стрижками", "Черновик"):
        assert visible in caption
    preview = await client.get(f"{MOD}/{cid}/preview", headers=auth(a.id))
    assert f'{MOD}/{cid}/photo' in preview.text and "05.01.2026" not in preview.text
    media = await client.get(f"{MOD}/{cid}/photo", headers=auth(a.id))
    assert media.content == cover and media.headers["content-type"] == "image/jpeg"
    assert (await client.get(f"{MOD}/{cid}/photo", headers=auth(stranger.id))).status_code == 403
    assert (await client.get(f"/external/{cid}/photo")).status_code == 404

    await process_update(bot, update(2, 101, f"edit:{cid}:1"), db_session)
    assert all("announced_on" not in action for action in callback_values(bot.edited[-1][2]["reply_markup"]) if action)
    await process_update(bot, update(3, 101, f"field:{cid}:1:photo"), db_session)
    message = update(4, 101, "", command=True, reply_to=bot.prompt_id).message
    data = message.model_dump(exclude_none=True)
    data["photo"] = [{"file_id": "fake-photo", "file_unique_id": "fake-unique", "width": 192, "height": 96}]
    uploaded = Update.model_validate({"update_id": 4, "message": data})
    await process_update(bot, uploaded, db_session)
    await process_update(bot, uploaded, db_session)
    assert bot.sent[-1][2]["photo"] == replacement
    await process_update(bot, update(5, 101, f"unphoto:{cid}:1"), db_session)
    assert "Данные изменились" in bot.edited[-1][1]
    await process_update(bot, update(6, 101, f"do:{cid}:2:publish"), db_session)
    await process_update(bot, update(7, 101, f"reason:{cid}:2:consent"), db_session)
    public = await client.get(f"/external/{cid}")
    assert f'/external/{cid}/photo' in public.text and "05.01.2026" not in public.text
    assert (await client.get(f"/external/{cid}/photo")).content == replacement
    await process_update(bot, update(8, 101, f"unphoto:{cid}:3"), db_session)
    assert "Фото снято" in bot.edited[-1][1]
    assert bot.edited[-1][2].get("photo") is None
    assert (await client.get(f"/external/{cid}/photo")).status_code == 404
    assert f"/external/{cid}/photo" not in (await client.get(f"/external/{cid}")).text
    for kind in ("claim", "removal"):
        screen = await client.get(f"/external/{cid}/{kind}", headers=auth(owner.id))
        assert screen.status_code == 200 and 'class="main-content external-page"' in screen.text
        assert 'name="announced_on"' not in screen.text and "05.01.2026" not in screen.text
    async with db_session() as db:
        row = await db.get(ExternalCardPhoto, cid)
        assert (row.origin, row.jpeg) == ("removed", None)
        assert await db.scalar(select(func.count()).select_from(ExternalEvent).where(ExternalEvent.action == "photo_replace")) == 1


async def test_master_bot_shows_anonymous_avatar_and_preserves_description(client, db_session, pilot):
    [item] = await imported(client, candidate(name="Вера Вымыслова",
                                              description="Вера Вымыслова делает женские стрижки."))
    bot = TelegramAPI()
    await process_update(bot, update(1, 101, "start"), db_session)
    cid = item["id"]
    _, text, options = bot.edited[-1]
    avatar = options["photo"]
    with Image.open(io.BytesIO(avatar)) as image:
        assert image.format == "JPEG"
        image.verify()
    assert "делает женские стрижки" in text
    assert "Вера" not in text and "Вымыслова" not in text and "05.01.2026" not in text
    await process_update(bot, update(2, 101, f"edit:{cid}:1"), db_session)
    assert bot.edited[-1][2]["photo"] == avatar
    assert not any(action and (action.endswith(":photo") or action.startswith("unphoto:"))
                   for action in callback_values(bot.edited[-1][2]["reply_markup"]))
    preview = await client.get(f"{MOD}/{cid}/preview", headers=auth(pilot[0].id))
    assert "Вера Вымыслова" in preview.text and f'src="{MOD}/{cid}/photo"' in preview.text
    for part in ("salon-head", "salon-cols", "salon-title", "salon-aside", "salon-about"):
        assert part in preview.text
    assert (await client.get(f"{MOD}/{cid}/photo", headers=auth(pilot[0].id))).content == avatar
    assert (await client.get(f"/external/{cid}/photo")).status_code == 404
    assert (await decide(client, pilot[0], cid, "publish", 1)).status_code == 303
    public = await client.get(f"/external/{cid}")
    assert f'src="/external/{cid}/photo"' in public.text
    assert f'href="/external/{cid}/source"' in public.text and "Предпросмотр" not in public.text
    assert (await client.get(f"/external/{cid}/photo")).content == avatar
    async with db_session() as db:
        assert await db.get(ExternalCardPhoto, cid) is None


def vk_gallery_transport(*, closed=0, mismatch=False, post_fields=None, wall_error=None, count=3):
    visits = []

    def photo(index):
        return {"type": "photo", "photo": {"sizes": [
            {"url": "https://127.0.0.1/untrusted", "width": 2000},
            {"url": f"https://sun.example.userapi.com/{index}", "width": 400},
        ]}}

    def handle(request):
        visits.append(request.url.path)
        if request.url.path.endswith("groups.getById"):
            form = parse_qs(request.content.decode())
            assert form["group_id"] == ["234"] and request.method == "POST"
            return httpx.Response(200, json={"response": {"groups": [{"id": 234, "is_closed": closed}]}})
        if request.url.path.endswith("wall.getById"):
            form = parse_qs(request.content.decode())
            assert form["posts"][0] in {"-234_7", "-234_8"}
            if wall_error:
                return httpx.Response(200, json={"error": {"error_code": wall_error}})
            return httpx.Response(200, json={"response": {"items": [{
                "id": int(form["posts"][0].split("_")[1]), "owner_id": -234, "post_type": "post",
                "from_id": 42 if mismatch else 101,
                "attachments": [photo(0), {"type": "link", "photo": photo(99)}] + [photo(i) for i in range(count)],
            } | (post_fields or {})]}})
        assert request.url.host == "sun.example.userapi.com"
        index = int(request.url.path[1:])
        return httpx.Response(200, content=image_bytes((index * 18 % 256, 21, 100)))

    return httpx.MockTransport(handle), visits


@pytest.mark.parametrize(("scenario", "expected"), [
    ({}, 8), ({"closed": 1}, 0), ({"closed": 2}, 0), ({"mismatch": True}, 0),
    ({"wall_error": 27}, 0), ({"post_fields": {"is_deleted": True}}, 0),
    ({"post_fields": {"access_key": "test-key"}}, 0), ({"post_fields": {"post_type": "copy"}}, 0),
    ({"post_fields": {"owner_id": -929}}, 0), ({"post_fields": {"id": 8}}, 0),
    ({"post_fields": {"from_id": -234, "signer_id": 101}}, 8),
])
async def test_vk_wall_gallery_validates_source_and_limits_downloads(scenario, expected):
    transport, visits = vk_gallery_transport(count=10, **scenario)
    async with httpx.AsyncClient(transport=transport) as http:
        for bad in ("http://vk.com/wall-234_7", "https://vk.com/wall101_7", "https://vk.com/wall-234_7?x=1"):
            assert await gallery.vk_gallery(http, bad, "personal", 101, "synthetic-token") == []
        assert not visits
        pictures = await gallery.vk_gallery(http, "https://vk.com/wall-234_7", "personal", 101, "synthetic-token")
        assert len(pictures) == expected
        assert all(image.startswith(b"\xff\xd8") for image in pictures)
        assert [path for path in visits if not path.startswith("/method")] == [f"/{i}" for i in range(expected)]


@pytest.fixture
def vk_gallery_mock(monkeypatch, pilot):
    transport, visits = vk_gallery_transport()
    client_class = httpx.AsyncClient
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_ALLOW_REAL", True)
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_VK_WALL_TOKEN", "test-wall-token")
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_BOT_TOKEN", "777:test-stage-token")
    monkeypatch.setattr(gallery.httpx, "AsyncClient", lambda **kwargs: client_class(transport=transport, **kwargs))
    return visits


async def test_gallery_requires_separate_telegram_approval_and_remembers_removal(client, db_session, pilot, vk_gallery_mock):
    moderator, second, _, stranger = pilot
    value = candidate(101, synthetic=False, source_post="wall-234_7")
    [result] = await imported(client, value)
    cid = result["id"]
    root, mod = f"/external/{cid}", f"{MOD}/{cid}"
    preview = await client.get(mod + "/preview", headers=auth(moderator.id))
    assert preview.status_code == 200 and "Фото объявления на проверке" in preview.text
    assert preview.headers["cache-control"] == "private, no-store" and "noindex" in preview.headers["x-robots-tag"]
    assert "ym-counter" not in preview.text and f'href="{root}/source"' not in preview.text
    numbers = re.findall(rf'<img src="{mod}/gallery/(\d+)"', preview.text)
    assert len(numbers) == 3
    private_photo = f"{mod}/gallery/{numbers[0]}"
    allowed = await client.get(private_photo, headers=auth(second.id))
    assert allowed.content == photos.normalize_photo(image_bytes((0, 21, 100)))
    assert allowed.headers["cache-control"] == "private, no-store"
    assert (await client.get(private_photo)).status_code == 403
    assert (await client.get(private_photo, headers=auth(stranger.id))).status_code == 403

    assert (await decide(client, moderator, cid, "publish", 1)).status_code == 303
    public = await client.get(root)
    assert public.status_code == 200 and "Фото объявления на проверке" not in public.text
    assert f"{root}/gallery/" not in public.text and f'href="{root}/source"' in public.text
    public_photo = f"{root}/gallery/{numbers[0]}"
    assert (await client.get(public_photo)).status_code == 404

    bot = TelegramAPI()
    await process_update(bot, update(1, 101, f"/card {cid}", command=True), db_session)
    assert f"gallery:{cid}:2" in callback_values(bot.sent[-1][2]["reply_markup"])
    await process_update(bot, update(2, 101, f"gallery:{cid}:2"), db_session)
    markup = bot.edited[-1][2]["reply_markup"]
    grant = mini_grant(markup, "Открыть объявление в VK")
    assert (await mini_call(client, grant, 101)).json()["links"][0]["url"] == "https://vk.com/wall-234_7"
    assert (await mini_call(client, grant, 102)).status_code == 403
    assert f"gallery_add:{cid}:2:1" in callback_values(markup)
    await process_update(bot, update(3, 101, f"gallery_add:{cid}:2:1"), db_session)
    prompt = bot.prompt_id
    await process_update(bot, update(4, 101, "Есть тестовое согласие на этот кадр",
                                     command=True, reply_to=prompt + 1), db_session)
    assert (await client.get(public_photo)).status_code == 404
    accepted = update(5, 101, "Есть тестовое согласие на этот кадр", command=True, reply_to=prompt)
    await process_update(bot, accepted, db_session)
    await process_update(bot, accepted, db_session)
    assert (await client.get(public_photo)).content == allowed.content
    assert (await client.get(f"{root}/gallery/{numbers[1]}")).status_code == 404
    public = await client.get(root)
    assert f'src="{public_photo}"' in public.text
    assert f'href="{public_photo}"' in public.text and f'src="{root}/photo"' in public.text
    assert f"{root}/gallery/" not in (await client.get("/salons")).text

    await process_update(bot, update(6, 101, f"gallery_remove:{cid}:3:1"), db_session)
    assert (await client.get(public_photo)).status_code == 404
    assert (await client.get(private_photo, headers=auth(moderator.id))).status_code == 404
    [repeated] = await imported(client, value)
    assert repeated["result"] == "unchanged"
    await process_update(bot, update(7, 101, f"gallery_add:{cid}:4:2"), db_session)
    await process_update(bot, update(8, 101, "Основание подтверждено", command=True, reply_to=bot.prompt_id), db_session)
    second_photo = f"{root}/gallery/{numbers[1]}"
    assert (await client.get(second_photo)).status_code == 200
    assert (await decide(client, moderator, cid, "hide", 5)).status_code == 303
    assert (await client.get(second_photo)).status_code == 404
    assert (await decide(client, moderator, cid, "publish", 6)).status_code == 303
    assert (await client.get(second_photo)).status_code == 404
    assert "/gallery/" not in (await client.get(root)).text
    assert vk_gallery_mock.count("/method/wall.getById") == 1

    async with db_session() as db:
        events = (await db.scalars(select(ExternalEvent).where(ExternalEvent.action == "gallery_approve")
                                  .order_by(ExternalEvent.version))).all()
        assert [(event.actor_id, event.channel, event.version) for event in events] == [
            (moderator.id, "telegram", 3), (moderator.id, "telegram", 5),
        ]
        assert events[0].basis == f"Фото №1 (запись {numbers[0]}): Есть тестовое согласие на этот кадр"
        rows = (await db.scalars(select(ExternalGalleryPhoto))).all()
        assert all(row.jpeg is None and row.state == "removed" for row in rows)


async def test_changing_draft_source_invalidates_old_gallery_and_stale_review(client, db_session, pilot, vk_gallery_mock):
    moderator = pilot[0]
    value = candidate(101, synthetic=False, source_post="wall-234_7")
    [result] = await imported(client, value)
    cid = result["id"]
    mod = f"{MOD}/{cid}"
    preview = await client.get(mod + "/preview", headers=auth(moderator.id))
    [first, *_] = re.findall(rf'<img src="{mod}/gallery/(\d+)"', preview.text)
    assert (await client.get(f"{mod}/gallery/{first}", headers=auth(moderator.id))).status_code == 200
    bot = TelegramAPI()
    await process_update(bot, update(1, 101, "start"), db_session)
    await process_update(bot, update(2, 101, f"gallery_add:{cid}:1:1"), db_session)
    old_prompt = bot.prompt_id
    [replacement] = await imported(client, value | {"source_post": "wall-234_8"})
    assert replacement["result"] == "updated"
    await process_update(bot, update(3, 101, "Проверено", command=True, reply_to=old_prompt), db_session)
    preview = await client.get(mod + "/preview", headers=auth(moderator.id))
    assert f"{mod}/gallery/{first}" not in preview.text and "Фото объявления на проверке" in preview.text
    assert (await client.get(f"{mod}/gallery/{first}", headers=auth(moderator.id))).status_code == 404
    await imported(client, value)
    preview = await client.get(mod + "/preview", headers=auth(moderator.id))
    assert "/gallery/" not in preview.text and "Фото объявления на проверке" not in preview.text
    assert vk_gallery_mock.count("/method/wall.getById") == 2
    async with db_session() as db:
        assert not (await db.scalars(select(ExternalEvent).where(ExternalEvent.action == "gallery_approve"))).all()


@pytest.fixture
def training_window(monkeypatch):
    from app.services import external_catalog_training as training

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(tg, "utcnow", lambda: now)
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_BOT_TOKEN", "777:test")
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_TRAINING_STAGE", True)
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_TRAINING_UNTIL", (now + timedelta(hours=72)).isoformat())
    return training


async def test_training_full_cycle_stays_private(client, db_session, pilot, training_window):
    bot = TelegramAPI()
    training = training_window
    first, second = 103, 104
    sequence = 0

    async def press(sender, value, **extra):
        nonlocal sequence
        sequence += 1
        await process_update(bot, update(sequence, sender, value, **extra), db_session)

    async def button(label, sender=first):
        markup = bot.edited[-1][2]["reply_markup"]
        value = next(b.callback_data for row in markup.inline_keyboard for b in row if b.text == label)
        await press(sender, value)
        return value

    async def screen(label, sender=first):
        grant = mini_grant(bot.edited[-1][2]["reply_markup"], label)
        return grant, await mini_call(client, grant, sender)

    await press(first, "/start", command=True)
    assert "откройте вымышленный источник" in bot.sent[-1][1]
    assert callback_values(bot.sent[-1][2]["reply_markup"]) == {"learn:start"}
    await press(first, "learn:start")
    session = await training.get(first)
    assert session and not session.gallery and session.status == "draft"
    preview, response = await screen("Предпросмотр учебного профиля")
    assert response.status_code == 200 and "О салоне" in response.json()["profile"]
    assert response.headers["cache-control"] == "no-store"
    assert (await mini_call(client, preview, first, token="888:fake")).status_code == 403
    assert (await mini_call(client, preview, first, value="Не сохранять")).status_code == 403
    source, response = await screen("Открыть учебный источник")
    assert response.status_code == 200 and "links" not in response.json()

    await press(second, "learn:start")
    assert (await training.get(second)).nonce != session.nonce
    assert (await mini_call(client, source, second)).status_code == 403
    await press(first, "learn:start")
    assert (await training.get(first)).nonce == session.nonce
    edit = await button("Изменить город")
    await press(second, edit)
    assert bot.answered[-1]["text"] == training.STALE
    await button("Новосибирск")
    assert (await training.get(first)).city == "Новосибирск"
    assert (await training.get(second)).city == "Томск"
    assert (await mini_call(client, preview, first)).status_code == 409
    await press(first, edit)
    assert bot.answered[-1]["text"] == training.STALE

    await button("Галерея объявления")
    _, response = await screen("Открыть учебную галерею")
    assert "Кадр №1" in response.json()["profile"]
    photo = await button("Допустить учебное фото")
    await press(first, photo)
    assert (await training.get(first)).gallery
    await button("К карточке")
    await button("Опубликовать в учебном режиме")
    await button("Учебное согласие владельца")
    result, response = await screen("Открыть результат")
    assert response.status_code == 200 and response.json()["title"] == "Учебная публикация"
    assert all(text in response.json()["profile"] for text in ("Новосибирск", "О салоне", "Фото работ"))
    assert (await mini_call(client, result, second)).status_code == 403
    assert (await client.get("/external/tg", params={"grant": result})).text.count(training.NAME) == 0
    assert training.NAME not in (await client.get("/salons")).text
    assert training.NAME not in (await client.get("/sitemap.xml")).text

    queue = await button("К очереди")
    assert "Личная учебная очередь" in bot.edited[-1][1]
    assert f"№1 · {training.NAME} · Опубликовано" in bot.edited[-1][1]
    assert "queue" not in callback_values(bot.edited[-1][2]["reply_markup"])
    await press(second, queue)
    assert bot.answered[-1]["text"] == training.STALE
    await press(first, "queue")
    assert bot.answered[-1]["text"] == "Доступ закрыт"
    await button("№2 · Черновик")
    assert training.CARD_NAMES[2] in bot.edited[-1][1]
    _, second_preview = await screen("Предпросмотр учебного профиля")
    assert training.CARD_NAMES[2] in second_preview.json()["profile"]
    assert (await mini_call(client, result, first)).status_code == 200
    await button("К очереди")
    await button("№1 · Опубликовано")
    assert (await screen("Открыть результат"))[1].status_code == 200

    await button("Снять учебную карточку")
    assert (await mini_call(client, result, first)).status_code == 409
    await button("Начать заново")
    replacement = await training.get(first)
    assert (replacement.status, replacement.city, replacement.gallery) == ("draft", "Томск", False)
    assert replacement.nonce != session.nonce
    async with db_session() as db:
        assert await db.scalar(select(func.count()).select_from(ExternalCard)) == 0
        assert await db.scalar(select(func.count()).select_from(ExternalEvent)) == 0
        assert await db.scalar(select(func.count()).select_from(ExternalBotInput)) == 0


async def test_training_preserves_legacy_publication_and_moderator_can_return_to_real_queue(
    client, db_session, pilot, training_window,
):
    [row] = await imported(client)
    bot = TelegramAPI()
    training = training_window
    moderator = 101
    old = {"nonce": "legacy_nonce", "revision": 3, "city": "Новосибирск", "gallery": True,
           "status": "published", "basis": training.REASONS["consent"]}
    storage_key = "external-training:" + training._digest(
        "key", f"{settings.EXTERNAL_CATALOG_TRAINING_UNTIL}:{moderator}",
    )
    await training.get_redis().set(storage_key, json.dumps(old), ex=training.seconds_left())

    await process_update(bot, update(1, moderator, "learn:start"), db_session)
    assert "Опубликовано в учебном режиме" in bot.edited[-1][1]
    result = mini_grant(bot.edited[-1][2]["reply_markup"], "Открыть результат")
    assert (await mini_call(client, result, moderator)).status_code == 200
    await process_update(bot, update(2, moderator, "learn:queue:legacy_nonce:3"), db_session)
    assert "queue" in callback_values(bot.edited[-1][2]["reply_markup"])
    await process_update(bot, update(3, moderator, "queue"), db_session)
    assert "Общая очередь" in bot.edited[-1][1]
    await process_update(bot, update(4, moderator, "start"), db_session)
    assert f"do:{row['id']}:1:publish" in callback_values(bot.edited[-1][2]["reply_markup"])
    assert await training.get_redis().get(storage_key) == json.dumps(old)


async def test_training_window_and_real_queue_separate(client, db_session, pilot, training_window, monkeypatch):
    [row] = await imported(client)
    bot = TelegramAPI()
    training = training_window
    await process_update(bot, update(1, 103, "/start", command=True, chat_id=-53, chat_type="group"), db_session)
    await process_update(bot, update(2, 103, "learn:start", chat_id=-53, chat_type="group"), db_session)
    await process_update(bot, update(3, 104, "learn:start", chat_id=103), db_session)
    assert all(reply["show_alert"] for reply in bot.answered)
    assert not bot.edited and not bot.sent and not await training.get(103)
    await process_update(bot, update(4, 101, "/start", command=True), db_session)
    assert callback_values(bot.sent[-1][2]["reply_markup"]) == {"start", "continue", "learn:start"}
    assert "возвращает к текущей" in bot.sent[-1][1] and "вымышленный источник" in bot.sent[-1][1]
    await process_update(bot, update(5, 101, "start"), db_session)
    assert f"do:{row['id']}:1:publish" in callback_values(bot.edited[-1][2]["reply_markup"])
    real_grant = mini_grant(bot.edited[-1][2]["reply_markup"], "Открыть оригинал в VK")
    await process_update(bot, update(6, 103, f"do:{row['id']}:1:publish"), db_session)
    assert bot.answered[-1]["text"] == "Доступ закрыт"
    assert (await mini_call(client, real_grant, 103)).status_code == 403
    await process_update(bot, update(7, 103, "learn:start"), db_session)
    grant = mini_grant(bot.edited[-1][2]["reply_markup"], "Предпросмотр учебного профиля")
    async with db_session() as db:
        assert (await db.get(ExternalCard, row["id"])).status == "draft"

    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_TRAINING_STAGE", False)
    assert (await mini_call(client, grant, 103)).status_code == 403
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_TRAINING_STAGE", True)
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_TRAINING_UNTIL", "")
    assert (await mini_call(client, grant, 103)).status_code == 403
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_TRAINING_UNTIL", (tg.utcnow() - timedelta(seconds=1)).isoformat())
    await process_update(bot, update(8, 103, "learn:start"), db_session)
    assert bot.answered[-1]["text"] == training.CLOSED
    assert (await mini_call(client, grant, 103)).status_code == 403
    await process_update(bot, update(9, 101, "/start", command=True), db_session)
    assert callback_values(bot.sent[-1][2]["reply_markup"]) == {"start", "continue"}
    assert "возвращает к текущей" in bot.sent[-1][1] and "вымышленный источник" not in bot.sent[-1][1]
    await process_update(bot, update(10, 103, "/start", command=True), db_session)
    assert training.CLOSED in bot.sent[-1][1] and "вымышленный источник" in bot.sent[-1][1]
    assert not callback_values(bot.sent[-1][2]["reply_markup"])
    assert (await mini_call(client, real_grant, 101)).status_code == 200
