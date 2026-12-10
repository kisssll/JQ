"""Сквозной прогон очереди и диалога на вымышленных карточках."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings
from app.external_catalog_bot import process_update
from app.models.external_catalog import ExternalCard, ExternalEvent, ExternalOperatorReview
from app.models.models import User
from app.services import external_catalog as catalog
from app.services import external_catalog_operator as op_review
from tests.test_external_catalog import FIRST_VK, TelegramAPI, callback_values, candidate, update

pytestmark = pytest.mark.asyncio


@pytest.fixture
def operator_settings(monkeypatch):
    for name, value in {
        "EXTERNAL_CATALOG_ENABLED": True, "EXTERNAL_CATALOG_ALLOW_REAL": False,
        "EXTERNAL_CATALOG_MODERATORS": {}, "EXTERNAL_CATALOG_REVIEW_OPERATORS": {},
    }.items():
        monkeypatch.setattr(settings, name, value)


async def test_batch_cap_carryover_priority_and_next_opening(db_session, operator_settings, monkeypatch):
    sessions = db_session
    async with sessions() as db:
        user = User(phone="+79992570119", hashed_password="synthetic", full_name="Вымышленный оператор")
        db.add(user)
        await db.flush()
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8181: user.id})
        await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 100 + i, lead_finder_review=True, lead_finder_touched=i == 50,
        )) for i in range(52)])
        review, card = await op_review.start_batch(db, user)
        assert review.batch == 1 and review.position == 1 and card.vk_id == FIRST_VK + 150
        actor_id, first = user.id, card.id
        await db.commit()
    async with sessions() as db:
        user = await db.get(User, actor_id)
        review, card = await op_review.start_batch(db, user)
        assert (review.batch, review.position, card.id) == (1, 1, first)
        assignments = (await db.scalars(select(ExternalOperatorReview).where(
            ExternalOperatorReview.actor_id == user.id).order_by(ExternalOperatorReview.position))).all()
        assert len(assignments) == 50
        for item in assignments:
            current, card = await op_review.current(db, user)
            assert current.card_id == item.card_id
            await op_review.transition(db, user, card.id, card.version, "skip", "Не подходит для публикации")
        assert await op_review.current(db, user) is None
        review, _ = await op_review.start_batch(db, user)
        assert review.batch == 2 and review.position == 1


async def test_bot_publish_then_wait_for_written(db_session, operator_settings, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from app.web import external_catalog as web
    sessions = db_session
    async with sessions() as db:
        user = User(phone="+79992570120", hashed_password="synthetic", full_name="Вымышленный оператор")
        mod = User(phone="+79992570121", hashed_password="synthetic", full_name="Вымышленный модератор")
        db.add_all([user, mod])
        await db.flush()
        uid, mid = user.id, mod.id
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8182: uid})
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_MODERATORS", {8183: mid})
        cards = await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 200 + i, lead_finder_review=True, lead_finder_touched=True, announced_on="2026-02-01",
        )) for i in range(2)])
    first, second = [entry["id"] for entry in cards]
    bot = TelegramAPI()
    bot.id = 778
    await process_update(bot, update(1, 8182, "/start", command=True), sessions)
    assert "Нет открытой пачки" in bot.sent[-1][1]
    await process_update(bot, update(2, 8182, "daily"), sessions)
    assert f"daily_publish:{first}:1" in callback_values(bot.edited[-1][2]["reply_markup"])
    assert "карточка 1/2" in bot.edited[-1][1]
    async with sessions() as db:
        user, mod = await db.get(User, uid), await db.get(User, mid)
        card = await catalog.get_card(db, first)
        await web.preview_access(db, user, card)
        with pytest.raises(HTTPException, match="403"):
            await web.preview_access(db, mod, card)
        with pytest.raises(HTTPException, match="422"):
            await op_review.transition(db, user, first, 1, "publish", "Проверено объявление")
        assert card.status == "draft"
    async with sessions() as db:
        async def signed_in(_request, current_db):
            return await current_db.get(User, uid)

        @asynccontextmanager
        async def form():
            yield {"version": "1", "source_checked": "1", "basis": "Уточнено по оригиналу",
                   "name": "Вымышленная студия Линия", "city": "Томск", "category": "strizhki",
                   "description": "Уточнили описание по открытому объявлению."}

        @asynccontextmanager
        async def missing_basis():
            async with form() as fields:
                fields["basis"] = "  "
                yield fields

        monkeypatch.setattr(web, "signed_in", signed_in)
        invalid = await web.review_preview_edit(first, SimpleNamespace(form=missing_basis), db)
        assert invalid.status_code == 422
        assert invalid.headers["content-type"] == "text/html; charset=utf-8"
        assert invalid.headers["cache-control"] == "private, no-store"
        body = invalid.body.decode()
        assert 'role="alert">Укажите основание' in body
        assert 'Уточнили описание по открытому объявлению.' in body
        assert 'minlength="3"' in body
        assert 'name="source_checked" value="1" required checked' in body
        assert (await catalog.get_card(db, first)).version == 1
        result = await web.review_preview_edit(first, SimpleNamespace(form=form), db)
        assert result.status_code == 303
    await process_update(bot, update(3, 8182, f"daily_publish:{first}:1"), sessions)
    assert f"daily_publish:{first}:2" in callback_values(bot.edited[-1][2]["reply_markup"])
    assert "Уточнили описание" in bot.edited[-1][1]
    await process_update(bot, update(4, 8182, f"daily_publish:{first}:2"), sessions)
    assert f"daily_can_notify:{first}:2" in callback_values(bot.edited[-1][2]["reply_markup"])
    await process_update(bot, update(5, 8182, f"daily_can_notify:{first}:2"), sessions)
    await process_update(bot, update(6, 8182, "Проверены основание и способ уведомления", command=True,
                                     reply_to=bot.prompt_id), sessions)
    assert f"daily_written:{first}:3" in callback_values(bot.sent[-1][2]["reply_markup"])
    assert "вручную" in bot.sent[-1][1]
    await process_update(bot, update(7, 8182, "daily"), sessions)
    assert f"daily_written:{first}:3" in callback_values(bot.edited[-1][2]["reply_markup"])
    await process_update(bot, update(8, 8182, f"daily_written:{first}:3"), sessions)
    assert f"daily_publish:{second}:1" in callback_values(bot.edited[-1][2]["reply_markup"])
    assert "карточка 2/2" in bot.edited[-1][1]
    await process_update(bot, update(9, 8182, f"daily_skip:{second}:1"), sessions)
    await process_update(bot, update(10, 8182, "Владелец недоступен для уведомления", command=True,
                                     reply_to=bot.prompt_id), sessions)
    async with sessions() as db:
        states = dict((await db.execute(select(ExternalCard.id, ExternalCard.status)
                      .where(ExternalCard.id.in_([first, second])))).all())
        assert states == {first: "published", second: "skipped"}
        actions = (await db.scalars(select(ExternalEvent.action).where(ExternalEvent.card_id == first)
                    .order_by(ExternalEvent.id))).all()
        assert actions == ["import", "edit", "publish", "notified"]
        [reimported] = await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 201, lead_finder_review=True, lead_finder_touched=True,
        ))])
        assert reimported == {"id": second, "status": "skipped", "result": "unchanged"}


async def test_failed_notification_retracts_but_keeps_current_card(db_session, operator_settings, monkeypatch):
    async with db_session() as db:
        user = User(phone="+79992570122", hashed_password="synthetic", full_name="Вымышленный оператор")
        db.add(user)
        await db.flush()
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8184: user.id})
        await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 300 + i, lead_finder_review=True,
        )) for i in range(2)])
        item, card = await op_review.start_batch(db, user)
        await op_review.transition(db, user, card.id, card.version, "publish",
                                   "Уведомление предварительно проверено", notice_possible=True)
        assert item.state == "notify"
        await op_review.transition(db, user, card.id, card.version, "retract", "VK не дал отправить сообщение")
        assert item.state == "review" and card.status == "draft"
        assert (await op_review.current(db, user))[1].id == card.id


def test_telegram_link_uses_dedicated_signing_key(monkeypatch):
    from app.services import external_catalog_telegram as tg

    monkeypatch.setattr(settings, "SECRET_KEY", "web-secret-one")
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_SIGNING_KEY", "")
    default = tg._link_signature("source.1.1.0", 1)
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_SIGNING_KEY", "catalog-only-test-key")
    scoped = tg._link_signature("source.1.1.0", 1)
    monkeypatch.setattr(settings, "SECRET_KEY", "web-secret-two")
    assert scoped != default
    assert scoped == tg._link_signature("source.1.1.0", 1)
    assert scoped != tg._link_signature("source.1.1.0", 2)

async def test_filter_preview_switch_and_resume_saved_position(db_session, operator_settings, monkeypatch):
    async with db_session() as db:
        user = User(phone="+79992570129", hashed_password="synthetic", full_name="Вымышленный оператор")
        db.add(user)
        await db.flush()
        actor_id = user.id
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8188: actor_id})
        await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 8100 + i, lead_finder_review=True, city="Миасс",
        )) for i in range(52)])
        await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 8200 + i, lead_finder_review=True, city="Томск", announced_on="2026-01-04",
        )) for i in range(11)])
        _, first = await op_review.start_batch(db, user)
        await op_review.transition(db, user, first.id, first.version, "skip", "Не подходит для публикации")
        review, card = await op_review.current(db, user)
        original = (review.batch, review.position, card.id)
        assert original[:2] == (1, 2)
        await db.commit()
    bot = TelegramAPI()
    await process_update(bot, update(1, 8188, "/start", command=True), db_session)
    assert {"daily_queue", "daily_filter", "daily_batches"} <= callback_values(bot.sent[-1][2]["reply_markup"])
    await process_update(bot, update(2, 8188, "daily_filter"), db_session)
    assert {"daily_filter_city", "daily_filter_public"} <= callback_values(bot.edited[-1][2]["reply_markup"])
    await process_update(bot, update(3, 8188, "daily_filter_city"), db_session)
    assert bot.sent[-1][2]["reply_markup"].force_reply is True
    from aiogram.types import Update
    event = update(4, 8188, "тОМСК", command=True, reply_to=bot.prompt_id).model_dump(by_alias=True)
    event["message"]["reply_to_message"]["text"] = bot.sent[-1][1]
    event["message"]["reply_to_message"]["from"] = {"id": bot.id, "is_bot": True, "first_name": "Витрина"}
    await process_update(bot, Update.model_validate(event), db_session)
    assert "Свободных анкет: 11." in bot.sent[-1][1]
    assert "Текущая пачка №1 не изменена." in bot.sent[-1][1]
    callbacks = callback_values(bot.sent[-1][2]["reply_markup"])
    take = next(code for code in callbacks if code and code.startswith("qt:"))
    page = next(code for code in callbacks if code and code.startswith("qp:"))
    await process_update(bot, update(5, 8188, page), db_session)
    assert "Показаны 11–11" in bot.edited[-1][1]
    async with db_session() as db:
        assert len((await db.scalars(select(ExternalOperatorReview))).all()) == 50
    await process_update(bot, update(6, 8188, take), db_session)
    assert "Пачка №2 · карточка 1/11" in bot.edited[-1][1]
    assert "Томск" in bot.edited[-1][1]
    await process_update(bot, update(7, 8188, take), db_session)
    assert "Текущая пачка изменилась." in bot.edited[-1][1]
    await process_update(bot, update(8, 8188, "daily_batches"), db_session)
    assert "№1 · отложена · осталось 49" in bot.edited[-1][1]
    await process_update(bot, update(9, 8188, "qb:1:2"), db_session)
    assert "Пачка №1 · карточка 2/50" in bot.edited[-1][1]
    await process_update(bot, update(10, 8188, "/city Омск", command=True), db_session)
    assert "Свободных анкет: 0." in bot.sent[-1][1]
    assert not any(code and code.startswith("qt:") for code in callback_values(bot.sent[-1][2]["reply_markup"]))
    async with db_session() as db:
        user = await db.get(User, actor_id)
        review, card = await op_review.current(db, user)
        assert (review.batch, review.position, card.id) == original
        assignments = (await db.scalars(select(ExternalOperatorReview))).all()
        assert len(assignments) == 61
        assert sum(row.state == "skipped" for row in assignments) == 1
        assert not any(row.state in {"notify", "notified"} for row in assignments)


async def test_cannot_switch_before_marking_publication_notice(db_session, operator_settings, monkeypatch):
    async with db_session() as db:
        user = User(phone="+79992570130", hashed_password="synthetic", full_name="Вымышленный оператор")
        db.add(user)
        await db.flush()
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8189: user.id})
        await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 8300 + i, lead_finder_review=True,
        )) for i in range(51)])
        review, card = await op_review.start_batch(db, user)
        await op_review.transition(db, user, card.id, card.version, "publish",
                                   "Тестовое согласие", notice_possible=True)
        pair, error = await op_review.switch_batch(db, user, review.batch)
        assert pair is None and "Сначала отметьте уведомление" in error
        assert (await op_review.current(db, user))[1].id == card.id
        assert len((await db.scalars(select(ExternalOperatorReview))).all()) == 50


async def test_filter_source_public_not_candidate_id(db_session, operator_settings, monkeypatch):
    async with db_session() as db:
        user = User(phone="+79992570128", hashed_password="synthetic", full_name="Вымышленный оператор")
        db.add(user)
        await db.flush()
        monkeypatch.setattr(settings, "EXTERNAL_CATALOG_REVIEW_OPERATORS", {8187: user.id})
        cards = await catalog.import_candidates(db, [catalog.Candidate.model_validate(candidate(
            FIRST_VK + 8200 + i, lead_finder_review=True,
        )) for i in range(3)])
        for row, url in zip(cards, ("https://vk.com/wall-123_10", "https://vk.com/wall-1234_10",
                                    "https://vk.com/wall-123a10")):
            (await db.get(ExternalCard, row["id"])).source_url = url
        await db.commit()
    bot = TelegramAPI()
    bot.id = 789
    await process_update(bot, update(1, 8187, "/public https://vk.ru/wall-123_99", command=True), db_session)
    assert "Свободных анкет: 1." in bot.sent[-1][1]
    take = next(code for code in callback_values(bot.sent[-1][2]["reply_markup"]) if code and code.startswith("qt:"))
    await process_update(bot, update(2, 8187, take), db_session)
    assert "карточка 1/1" in bot.edited[-1][1]
    async with db_session() as db:
        assignments = (await db.scalars(select(ExternalOperatorReview))).all()
        assert [row.card_id for row in assignments] == [cards[0]["id"]]


async def test_public_filter_resolves_only_vk_alias(monkeypatch):
    from app.services import external_catalog_queue_filter as queue_filter
    monkeypatch.setattr(settings, "EXTERNAL_CATALOG_VK_TOKEN", "test-token")
    seen = []

    class Client:
        def __init__(self, **options):
            assert options["follow_redirects"] is False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_):
            pass
        async def post(self, url, data):
            seen.append((url, data["group_id"]))
            from httpx import Response, Request
            return Response(200, request=Request("POST", url), json={"response": {"groups": [{"id": 913}]}})

    monkeypatch.setattr(queue_filter.httpx, "AsyncClient", Client)
    with pytest.raises(HTTPException):
        await queue_filter.public_id("https://vk.ru.example.org/beauty")
    assert await queue_filter.public_id("vk.ru/beauty") == 913
    assert seen == [("https://api.vk.com/method/groups.getById", "beauty")]
