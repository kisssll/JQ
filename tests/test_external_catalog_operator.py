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
