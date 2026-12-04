"""Приёмочные сценарии без обращений во ВКонтакте и Telegram."""

import asyncio
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from aiogram.types import Update
from sqlalchemy import func, select

from app.api.v1.endpoints import auth_vk
from app.core.config import settings
from app.core.security import create_access_token
from app.external_catalog_bot import deliver_digest, process_update
from app.models.external_catalog import ExternalBotDelivery, ExternalCard, ExternalEvent, ExternalRequest
from app.models.models import Master, Salon, SalonMember, SalonModerationStatus, SalonRole, Service, User
from app.services import external_catalog as catalog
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

    async def edit_message_text(self, text, **kwargs):
        self.edited.append((kwargs["chat_id"], text, kwargs))

    async def answer_callback_query(self, callback_query_id, **kwargs):
        self.answered.append(kwargs)


def update(update_id, sender, value, *, command=False, chat_id=None, chat_type="private"):
    user = {"id": sender, "is_bot": False, "first_name": "Вымышленный"}
    message = {"message_id": 1, "date": 1770000000, "from": user,
               "chat": {"id": chat_id or sender, "type": chat_type}, "text": value if command else "Очередь"}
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
    assert f"do:{first}:1:skip" in actions and f"do:{first}:1:publish" not in actions
    await process_update(restarted, update(3, 104, f"do:{first}:1:skip"), db_session)
    assert restarted.answered[-1]["text"] == "Доступ закрыт"
    await process_update(restarted, update(4, 101, f"do:{first}:1:skip", chat_id=102), db_session)
    assert restarted.answered[-1]["text"] == "Доступ закрыт"
    assert (await decide(client, a, first, "review", 1)).status_code == 303
    await process_update(restarted, update(5, 101, "continue"), db_session)
    markup = restarted.edited[-1][2]["reply_markup"]
    assert f"do:{first}:1:publish" in callback_values(markup)
    assert "Вымышленная студия" not in restarted.edited[-1][1] and "vk.com" not in str(markup)
    assert f"do:{first}:1:publish" not in callback_values((await _other_markup(restarted, db_session, 6)))
    event = update(7, 101, f"do:{first}:1:publish")
    await process_update(restarted, event, db_session)
    await process_update(restarted, event, db_session)
    assert "Опубликован" in restarted.edited[-1][1]
    assert sum(1 for entry in restarted.edited if "Опубликован" in entry[1]) == 1
    await process_update(restarted, update(8, 102, f"do:{first}:1:skip"), db_session)
    assert "Опубликован" in restarted.edited[-1][1]
    await process_update(restarted, update(9, 102, f"next:{first}"), db_session)
    assert f"Черновик №{second}" in restarted.edited[-1][1]
    async with db_session() as db:
        event = await db.scalar(select(ExternalEvent).where(ExternalEvent.action == "publish"))
        assert (event.actor_id, event.channel) == (a.id, "telegram")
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
