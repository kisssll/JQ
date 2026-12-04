"""Поллер отдельного Telegram-бота модерации внешнего каталога."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.db.session import AsyncSessionLocal, engine
from app.models.external_catalog import ExternalBotCursor, ExternalBotDelivery, ExternalBotDesk, ExternalCard
from app.services import external_catalog as catalog
from app.web.service_categories import slug_to_label

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def callback(label, data):
    return InlineKeyboardButton(text=label, callback_data=data)


def keyboard(*buttons):
    return InlineKeyboardMarkup(inline_keyboard=[[b] for b in buttons])


def start_markup():
    return keyboard(callback("Начать", "start"), callback("Продолжить", "continue"))


@dataclass
class Reply:
    text: str
    markup: InlineKeyboardMarkup
    unauthorized: bool = False


async def digest(db):
    count = await db.scalar(select(func.count()).select_from(catalog.queue_query().order_by(None).subquery()))
    return f"Общая очередь\nКарточек к проверке: {count}."


async def desk_card(db, user, *, resume=False, exclude=None):
    stmt = catalog.queue_query()
    if resume:
        desk = await db.get(ExternalBotDesk, user.id)
        if desk:
            card = await db.scalar(stmt.where(ExternalCard.id == desk.card_id))
            if card:
                return card
    if exclude is not None:
        stmt = stmt.where(ExternalCard.id != exclude)
    card = await db.scalar(stmt.limit(1))
    if card:
        row = insert(ExternalBotDesk).values(actor_id=user.id, card_id=card.id)
        await db.execute(row.on_conflict_do_update(
            index_elements=[ExternalBotDesk.actor_id], set_={"card_id": row.excluded.card_id},
        ))
    return card


async def card_reply(db, user, card, *, actions=True):
    buttons = [
        InlineKeyboardButton(text="Открыть на Руми",
                             url=catalog.absolute_url(f"/external/moderation/{card.id}"))
    ]
    if actions:
        buttons.extend(
            callback(catalog.TRANSITIONS[key][2], f"do:{card.id}:{card.version}:{key}")
            for key in await catalog.available_actions(db, card, user.id, telegram=True)
        )
        buttons.append(callback("Обновить статус", f"refresh:{card.id}"))
    buttons.append(callback("Продолжить", f"next:{card.id}"))
    return Reply(
        f"Черновик №{card.id}\n{card.city}\n{slug_to_label(card.category)}\n{catalog.STATUS_LABELS[card.status]}",
        keyboard(*buttons),
    )


async def prepare_reply(db, update):
    callback_query = update.callback_query
    message = callback_query.message if callback_query else update.message
    sender = callback_query.from_user if callback_query else getattr(message, "from_user", None)
    if not message or not sender or message.chat.type != "private":
        return None
    user = await catalog.telegram_moderator(db, sender.id, message.chat.id)
    if not user:
        return Reply("Доступ закрыт", keyboard(), unauthorized=True) if callback_query else None

    if not callback_query:
        command = (message.text or "").split(maxsplit=1)
        if command and command[0].split("@")[0] in {"/start", "/status"}:
            return Reply(await digest(db), start_markup())
        return None

    parts = (callback_query.data or "").split(":")
    command = parts[0]
    try:
        if command in {"start", "continue", "next"}:
            exclude = int(parts[1]) if command == "next" else None
            card = await desk_card(db, user, resume=command == "continue", exclude=exclude)
            if card:
                return await card_reply(db, user, card)
            return Reply("В очереди пока нет следующей карточки.", start_markup())
        if command in {"do", "refresh"}:
            card_id = int(parts[1])
            if not 0 < card_id < 2**31:
                raise ValueError
            if command == "do":
                _, _, version, action = parts
                try:
                    card = await catalog.moderate(db, user, card_id, int(version), action,
                                                  channel="telegram", commit=False)
                except HTTPException as error:
                    if error.status_code != 409:
                        raise
                    card = await catalog.get_card(db, card_id)
                return await card_reply(db, user, card, actions=False)
            card = await catalog.get_card(db, card_id)
            return await card_reply(db, user, card)
    except (ValueError, IndexError, HTTPException):
        return Reply("Карточка недоступна.", start_markup())
    return None


async def process_update(bot, update, sessions=AsyncSessionLocal):
    """Решение и отметка update фиксируются вместе до ответа Telegram."""
    async with sessions() as db:
        await db.execute(insert(ExternalBotCursor).values(bot_id=bot.id, offset=0).on_conflict_do_nothing())
        cursor = await db.get(ExternalBotCursor, bot.id, with_for_update=True)
        if update.update_id < cursor.offset:
            return
        reply = await prepare_reply(db, update)
        cursor.offset = update.update_id + 1
        await db.commit()
    try:
        cq = update.callback_query
        if cq:
            await bot.answer_callback_query(cq.id, text=reply.text if reply and reply.unauthorized else None,
                                            show_alert=bool(reply and reply.unauthorized))
            if reply and not reply.unauthorized:
                await bot.edit_message_text(reply.text, chat_id=cq.message.chat.id, message_id=cq.message.message_id,
                                            reply_markup=reply.markup, link_preview_options=NO_PREVIEW)
        elif reply and update.message:
            await bot.send_message(update.message.chat.id, reply.text, reply_markup=reply.markup)
    except TelegramBadRequest as error:
        if "message is not modified" in error.message.lower():
            return
        # Старое или неизменившееся сообщение можно обновить через /status.
        if reply and not reply.unauthorized and update.callback_query:
            await bot.send_message(update.callback_query.message.chat.id, reply.text, reply_markup=reply.markup)


async def deliver_digest(bot, now, sessions=AsyncSessionLocal):
    if now.hour < settings.EXTERNAL_CATALOG_DIGEST_HOUR:
        return
    for chat_id in settings.EXTERNAL_CATALOG_MODERATORS:
        key = (bot.id, chat_id, now.date())
        async with sessions() as db:
            if not await catalog.telegram_moderator(db, chat_id, chat_id):
                continue
            row = insert(ExternalBotDelivery).values(bot_id=key[0], chat_id=key[1], day=key[2], state="reserved")
            reserved = await db.scalar(row.on_conflict_do_update(
                index_elements=[ExternalBotDelivery.bot_id, ExternalBotDelivery.chat_id, ExternalBotDelivery.day],
                set_={"state": "reserved"}, where=ExternalBotDelivery.state == "retry",
            ).returning(ExternalBotDelivery.bot_id))
            if reserved is None:
                continue
            summary = await digest(db)
            await db.commit()
        # При неизвестном результате повтор мог бы доставить вторую сводку.
        state = "sent"
        try:
            await bot.send_message(chat_id, summary, reply_markup=start_markup())
        except TelegramRetryAfter:
            state = "retry"
        except (TelegramForbiddenError, TelegramBadRequest):
            state = "rejected"
        except TelegramAPIError:
            state = "unknown"
        async with sessions() as db:
            delivery = await db.get(ExternalBotDelivery, key, with_for_update=True)
            delivery.state = state
            await db.commit()


async def polling(bot):
    async with engine.connect() as lock:
        # Число бота стабильно при ротации токена. Блокировку держит отдельное
        # соединение только на время жизни поллера.
        lock_id = -bot.id
        acquired = await lock.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_id})
        await lock.commit()
        if not acquired:
            raise RuntimeError("Поллер бота модерации уже работает")
        try:
            while True:
                await lock.execute(text("SELECT 1"))
                await lock.commit()
                try:
                    await deliver_digest(bot, datetime.now(ZoneInfo(settings.DEFAULT_TIMEZONE)))
                    async with AsyncSessionLocal() as db:
                        cursor = await db.get(ExternalBotCursor, bot.id)
                        offset = cursor.offset if cursor else None
                    items = await bot.get_updates(offset=offset, timeout=25,
                                                  allowed_updates=["message", "callback_query"])
                    await lock.execute(text("SELECT 1"))
                    await lock.commit()
                    for item in items:
                        await process_update(bot, item)
                except TelegramRetryAfter as error:
                    await asyncio.sleep(error.retry_after)
                except TelegramAPIError as error:
                    # Исключение HTTP-клиента может содержать URL с токеном.
                    log.warning("Сбой Telegram: %s", type(error).__name__)
                    await asyncio.sleep(10)
        finally:
            if not lock.invalidated:
                await lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_id})
                await lock.commit()


async def main():
    token = settings.EXTERNAL_CATALOG_BOT_TOKEN
    if not settings.EXTERNAL_CATALOG_ENABLED or not token or not settings.EXTERNAL_CATALOG_MODERATORS:
        log.info("Поллер внешнего каталога выключен")
        await asyncio.Event().wait()
        return
    if token == settings.TG_BOT_TOKEN or token.split(":")[0] == settings.TG_BOT_TOKEN.split(":")[0]:
        raise RuntimeError("Для модерации требуется отдельный Telegram-бот")
    if not 0 <= settings.EXTERNAL_CATALOG_DIGEST_HOUR <= 23:
        raise RuntimeError("Проверьте час доставки дневной сводки")
    async with Bot(token, session=AiohttpSession(proxy=settings.TG_PROXY_URL or None)) as bot:
        await polling(bot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(main())
    except Exception as error:
        log.error("Поллер остановлен: %s", type(error).__name__)
        raise SystemExit(1) from None
