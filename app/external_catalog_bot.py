"""Поллер отдельного Telegram-бота модерации внешнего каталога."""

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import ForceReply
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.db.session import AsyncSessionLocal, engine
from app.models.external_catalog import ExternalBotCursor, ExternalBotDelivery
from app.services import external_catalog as catalog
from app.services import external_catalog_training as training
from app.services.external_catalog_telegram import get_input
from app.services.external_catalog_bot_actions import digest, prepare_reply, start_markup
from app.services.external_catalog_bot_media import clear_keyboard, edit_card_message, receive_photo, send_card_message

log = logging.getLogger(__name__)


async def process_update(bot, update, sessions=AsyncSessionLocal):
    """Решение и отметка update фиксируются вместе до ответа Telegram."""
    async with sessions() as db:
        await db.execute(insert(ExternalBotCursor).values(bot_id=bot.id, offset=0).on_conflict_do_nothing())
        cursor = await db.get(ExternalBotCursor, bot.id, with_for_update=True)
        if update.update_id < cursor.offset:
            return
        reply = await prepare_reply(db, update, lambda attachment: receive_photo(bot, attachment), bot_id=bot.id)
        cursor.offset = update.update_id + 1
        await db.commit()
    cq = update.callback_query
    if cq:
        try:
            await bot.answer_callback_query(cq.id, text=reply.text if reply and reply.unauthorized else None,
                                            show_alert=bool(reply and reply.unauthorized))
        except TelegramBadRequest:
            # Ответ на callback может устареть, а смену состояния всё равно нужно показать.
            pass
    if not reply or reply.unauthorized:
        return
    chat_id = cq.message.chat.id if cq else update.message.chat.id
    if cq and not reply.prompt_nonce and not isinstance(reply.markup, ForceReply):
        try:
            await edit_card_message(bot, reply, chat_id, cq.message.message_id)
            return
        except TelegramBadRequest as error:
            if "message is not modified" in error.message.lower():
                return
            await clear_keyboard(bot, chat_id, cq.message.message_id)
    sent = await send_card_message(bot, chat_id, reply)
    if reply.prompt_nonce:
        async with sessions() as db:
            row = await get_input(db, reply.actor_id, lock=True)
            if row and row.nonce == reply.prompt_nonce:
                row.prompt_message_id = sent.message_id
                await db.commit()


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
            await bot.send_message(chat_id, summary, reply_markup=start_markup(), protect_content=True)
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
    can_poll = settings.EXTERNAL_CATALOG_MODERATORS or settings.EXTERNAL_CATALOG_REVIEW_OPERATORS or training.seconds_left()
    if not settings.EXTERNAL_CATALOG_ENABLED or not token or not can_poll:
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
