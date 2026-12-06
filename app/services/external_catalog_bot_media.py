"""Доставка выбранного фото и безопасный приём замены в личном чате."""

import asyncio
import io
from functools import cache
from pathlib import Path

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import BufferedInputFile, InputMediaPhoto, LinkPreviewOptions
from fastapi import HTTPException

from app.services.external_catalog_photos import normalize_photo
from app.services.uploads import MAX_UPLOAD_BYTES, UploadError

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
MASTER_AVATAR_PATH = Path(__file__).resolve().parents[2] / "static/images/external-master-avatar.jpg"


@cache
def master_avatar() -> bytes:
    return MASTER_AVATAR_PATH.read_bytes()


class PhotoBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_UPLOAD_BYTES:
            raise UploadError("Фото больше 5 МБ")
        return super().write(data)


async def receive_photo(bot, attachment):
    if (attachment.file_size or 0) > MAX_UPLOAD_BYTES:
        raise HTTPException(422, "Фото больше 5 МБ")
    try:
        buffer = PhotoBuffer()
        await bot.download(attachment, destination=buffer, timeout=10)
        return await asyncio.to_thread(normalize_photo, buffer.getvalue())
    except UploadError as error:
        raise HTTPException(422, str(error)) from None
    except (TelegramAPIError, TimeoutError, OSError):
        raise HTTPException(422, "Фото не удалось получить. Отправьте его ещё раз") from None


def image_file(data):
    return BufferedInputFile(data, filename="card.jpg")


async def edit_card_message(bot, reply, chat_id, message_id):
    common = {"chat_id": chat_id, "message_id": message_id, "reply_markup": reply.markup}
    if reply.photo:
        return await bot.edit_message_media(
            media=InputMediaPhoto(media=image_file(reply.photo), caption=reply.text), **common,
        )
    return await bot.edit_message_text(reply.text, link_preview_options=NO_PREVIEW, **common)


async def send_card_message(bot, chat_id, reply):
    common = {"reply_markup": reply.markup, "protect_content": True}
    if reply.photo:
        return await bot.send_photo(chat_id, image_file(reply.photo), caption=reply.text, **common)
    return await bot.send_message(chat_id, reply.text, **common)


async def clear_keyboard(bot, chat_id, message_id):
    try:
        await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
    except TelegramBadRequest:
        pass
