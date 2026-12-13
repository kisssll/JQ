"""Ручные карточки через личный чат, Mini App и каталог."""

import asyncio
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.external_catalog_bot import process_update
from app.models.external_catalog import ExternalCard, ExternalEvent, ExternalOperatorReview
from app.services import external_catalog as catalog
from app.services import external_catalog_operator as op_review
from app.services import external_catalog_telegram as tg
from tests.test_external_catalog import (
    FIRST_VK, MOD, TelegramAPI, auth, callback_values, candidate, decide, imported, mini_call, pilot, update,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def reviewers(pilot, monkeypatch):
    creator, other, moderator, stranger = pilot
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_BOT_TOKEN", "778:test-manual-bot")
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8181: creator.id, 8182: other.id})
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_MODERATORS", {8183: moderator.id})
    return creator, other, moderator, stranger


def fields(prefix="club", vk_id=FIRST_VK, **changes):
    return {
        "source": f"https://vk.com/{prefix}{vk_id}", "name": "Вымышленная студия Ива",
        "city": "Томск", "category": "strizhki", "description": "Стрижки и укладки в учебной студии.",
    } | changes


async def open_manual(sessions, sender=8181):
    bot = TelegramAPI()
    bot.id = sender
    await process_update(bot, update(1, sender, "/start", command=True), sessions)
    assert "manual" in callback_values(bot.sent[-1][2]["reply_markup"])
    await process_update(bot, update(2, sender, "manual"), sessions)
    buttons = [row[0] for row in bot.edited[-1][2]["reply_markup"].inline_keyboard if row[0].web_app]
    assert [button.text for button in buttons] == ["Салон", "Соло-мастер"]
    return [parse_qs(urlsplit(button.web_app.url).query)["grant"][0] for button in buttons]


async def test_manual_menu_previews_and_moderator_publishes(client, db_session, reviewers):
    creator, other, moderator, stranger = reviewers
    salon, solo = await open_manual(db_session)
    assert (await mini_call(client, salon, 8181)).json()["manual"]["name_label"] == "Публичное название"
    for prefix, grant, vk_id in [("public", salon, FIRST_VK), ("id", solo, FIRST_VK + 1)]:
        name = "Вымышленная студия Ива" if prefix == "public" else "Вымышленный мастер Анна"
        response = await mini_call(client, grant, 8181, manual=fields(prefix, vk_id, name=name))
        assert response.status_code == 200, response.text
        result = response.json()
        card_id = result["card_id"]
        assert name in result["profile"]
        assert card_id and result["title"] == "Черновик сохранён"
        assert (await client.get(f"/external/{card_id}")).status_code == 404
        assert (await client.get(f"/external/{card_id}/source")).status_code == 403
        assert name not in (await client.get("/salons")).text
        preview = f"{MOD}/{card_id}/preview"
        assert (await client.get(preview)).status_code == 303
        assert (await client.get(preview, headers=auth(creator.id))).status_code == 200
        assert (await client.get(preview, headers=auth(other.id))).status_code == 403
        assert (await client.get(preview, headers=auth(stranger.id))).status_code == 403
        assert (await client.get(preview, headers=auth(moderator.id))).status_code == 200
        assert (await decide(client, creator, card_id, "publish", 1)).status_code == 403
        assert (await decide(client, moderator, card_id, "publish", 1, source_checked="")).status_code == 422
        assert (await decide(client, moderator, card_id, "publish", 1)).status_code == 303
        assert name in (await client.get(f"/external/{card_id}")).text
        async with db_session() as db:
            card = await db.get(ExternalCard, card_id)
            events = (await db.scalars(select(ExternalEvent).where(ExternalEvent.card_id == card_id)
                                      .order_by(ExternalEvent.id))).all()
            assert card.lead_finder_review is False and card.salon_id is None and card.owner_id is None
            expected_prefix = "club" if prefix == "public" else "id"
            assert card.source_url == f"https://vk.com/{expected_prefix}{vk_id}"
            assert [(e.action, e.actor_id) for e in events] == [
                ("manual_create", creator.id), ("publish", moderator.id),
            ]


async def test_manual_retries_import_and_batch_isolation(client, db_session, reviewers):
    creator, _, _, _ = reviewers
    existing = (await imported(client, candidate(FIRST_VK + 4, kind="organization", lead_finder_review=True)))[0]
    async with db_session() as db:
        user = await db.get(type(creator), creator.id)
        assignment, card = await op_review.start_batch(db, user)
        assert card.id == existing["id"]
        batch = (assignment.batch, assignment.position, assignment.card_id, assignment.state)
        await db.commit()
    salon, _ = await open_manual(db_session)
    occupied = await mini_call(client, salon, 8181, manual=fields("public", FIRST_VK + 4))
    assert occupied.status_code == 409 and "profile" not in occupied.json()
    requests = [mini_call(client, salon, 8181, manual=fields(prefix, FIRST_VK + 5))
                for prefix in ("club", "public")]
    first, second = await asyncio.gather(*requests)
    assert first.status_code == second.status_code == 200
    assert {first.json()["title"], second.json()["title"]} == {"Черновик сохранён", "Черновик уже есть"}
    cid = first.json()["card_id"]
    assert second.json()["card_id"] == cid

    replay = await mini_call(client, salon, 8181, manual=fields("public", FIRST_VK + 5, name="Другое название"))
    assert replay.status_code == 200 and "Другое название" not in replay.json()["profile"]
    other_grant, _ = await open_manual(db_session, sender=8182)
    duplicate = await mini_call(client, other_grant, 8182, manual=fields("club", FIRST_VK + 5))
    assert duplicate.status_code == 409 and "profile" not in duplicate.json()
    for review in (False, True):
        imported_card = (await imported(client, candidate(
            FIRST_VK + 5, kind="organization", lead_finder_review=review, lead_finder_touched=review,
            name="Импортное название",
        )))[0]
        assert imported_card == {"id": cid, "status": "draft", "result": "unchanged"}

    async with db_session() as db:
        user = await db.get(type(creator), creator.id)
        current, _ = await op_review.current(db, user)
        assert (current.batch, current.position, current.card_id, current.state) == batch
        assert (await db.scalars(select(ExternalOperatorReview.card_id))).all() == [existing["id"]]
        card = await db.get(ExternalCard, cid)
        assert card.name == "Вымышленная студия Ива" and card.version == 1
        assert not card.lead_finder_review and not card.lead_finder_touched
        events = (await db.scalars(select(ExternalEvent.action).where(ExternalEvent.card_id == cid))).all()
        assert events == ["manual_create"]
        queue = (await db.scalars(op_review.open_cards())).all()
        assert cid not in [item.id for item in queue]


async def test_manual_validates_role_grant_source_and_copy(client, db_session, reviewers, monkeypatch):
    creator, _, _, _ = reviewers
    salon, solo = await open_manual(db_session)
    other_grant = salon.rsplit(".", 1)[0] + "." + "0" * 64
    for grant, sender, extra in [(salon, 8182, {}), (salon, 8183, {}), (salon, 9999, {}),
                                 (other_grant, 8181, {}), (salon, 8181, {"age": 301})]:
        assert (await mini_call(client, grant, sender, **extra)).status_code == 403
    bad_fields = [
        {"source": f"http://vk.com/club{FIRST_VK}"}, {"source": f"https://vk.com.evil.test/club{FIRST_VK}"},
        {"source": "https://vk.com/studio_iva"}, {"source": f"https://vk.com/wall-{FIRST_VK}_1"},
        {"source": f"https://vk.com/id{FIRST_VK}"}, {"source": "https://vk.com/club42"},
        {"description": "Для записи звоните +7 999 123 45 67"}, {"city": "Вымышленный город"},
        {"category": "unknown"}, {"kind": "person"},
    ]
    for change in bad_fields:
        response = await mini_call(client, salon, 8181, manual=fields(**change))
        assert response.status_code in {403, 422}, change
    assert (await mini_call(client, solo, 8181, manual=fields())).status_code == 422
    clock = tg.utcnow()
    monkeypatch.setattr(tg, "utcnow", lambda: clock + timedelta(minutes=6))
    assert (await mini_call(client, salon, 8181)).status_code == 403
    monkeypatch.setattr(tg, "utcnow", lambda: clock)
    async with db_session() as db:
        assert (await db.scalars(select(ExternalCard))).all() == []
        operator = await db.get(type(creator), creator.id)
        operator.is_active = False
        await db.commit()
    assert (await mini_call(client, salon, 8181, manual=fields())).status_code == 403
