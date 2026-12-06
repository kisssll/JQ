"""Выбранное фото хранится отдельно от карточки и доступно только по её правам."""

import asyncio
import io
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.models.external_catalog import ExternalCardPhoto
from app.services import external_catalog as catalog
from app.services.uploads import MAX_UPLOAD_BYTES, UploadError, process_image

VK_GROUPS = "https://api.vk.com/method/groups.getById"
MASTER_AVATAR_PATH = Path(__file__).resolve().parents[2] / "static/images/external-master-avatar.jpg"
VK_CDN = ("userapi.com", "vkuserphoto.ru", "vk-cdn.net")


@cache
def master_avatar() -> bytes:
    return MASTER_AVATAR_PATH.read_bytes()


def normalize_photo(data):
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError("Фото больше 5 МБ")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            width, height = opened.size
            if min(width, height) < 32 or width * height > 24_000_000 or max(width, height) > 20 * min(width, height):
                raise UploadError("Фото имеет неподходящий размер")
        return process_image(data, "salons")
    except (OSError, Image.DecompressionBombError) as error:
        raise UploadError("Файл не является подходящим изображением") from error


def allowed_cdn(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        return (parsed.scheme == "https" and parsed.port in (None, 443) and parsed.username is None
                and parsed.password is None and not parsed.fragment
                and any(host.endswith("." + suffix) for suffix in VK_CDN))
    except ValueError:
        return False


async def download_vk_image(http, url):
    if not allowed_cdn(url):
        return None
    try:
        async with http.stream("GET", url, follow_redirects=False) as response:
            if response.status_code != 200:
                return None
            chunks = bytearray()
            async for part in response.aiter_bytes():
                if len(chunks) + len(part) > MAX_UPLOAD_BYTES:
                    return None
                chunks.extend(part)
        return await asyncio.to_thread(normalize_photo, bytes(chunks))
    except (httpx.HTTPError, UploadError):
        return None


async def vk_photo(http, vk_id, token):
    try:
        response = await http.post(VK_GROUPS, data={
            "group_id": str(vk_id), "fields": "cover,photo_200,photo_100",
            "access_token": token, "v": "5.199",
        })
        response.raise_for_status()
        groups = response.json().get("response")
        if isinstance(groups, dict):
            groups = groups.get("groups")
        group = groups[0] if isinstance(groups, list) and groups else None
        if not isinstance(group, dict) or group.get("id") != vk_id or group.get("deactivated"):
            return None
        cover = group.get("cover") or {}
        images = cover.get("images") if isinstance(cover, dict) and cover.get("enabled") else []
        choices = sorted(
            (image for image in images or [] if isinstance(image, dict) and isinstance(image.get("width"), int)),
            key=lambda image: image["width"], reverse=True,
        )
        links = [("cover", image.get("url")) for image in choices]
        links.extend(("avatar", group.get(size)) for size in ("photo_200", "photo_100"))
        for origin, url in links:
            data = await download_vk_image(http, url)
            if data:
                return origin, data
    except (httpx.HTTPError, AttributeError, ValueError):
        return None
    return None


async def selected_photo(db, card):
    if card.kind != "organization" or card.status == "removed":
        return None
    return await db.scalar(select(ExternalCardPhoto.jpeg).where(ExternalCardPhoto.card_id == card.id))


async def profile_photo(db, card):
    if card.status == "removed":
        return None
    if card.kind == "person":
        return master_avatar()
    return await selected_photo(db, card)


async def ensure_vk_photo(db, card):
    """Пополняем черновик. Ручной выбор, включая снятие, имеет приоритет."""
    if card.kind != "organization" or card.synthetic or card.status != "draft" or not settings.EXTERNAL_CATALOG_VK_TOKEN:
        return False
    if await db.get(ExternalCardPhoto, card.id):
        return False
    expected = card.version
    try:
        async with asyncio.timeout(7), httpx.AsyncClient(timeout=3, follow_redirects=False) as http:
            downloaded = await vk_photo(http, card.vk_id, settings.EXTERNAL_CATALOG_VK_TOKEN)
    except TimeoutError:
        return False
    if downloaded is None:
        return False
    current = await catalog.get_card(db, card.id, lock=True)
    if current.status != "draft" or current.version != expected:
        return False
    origin, data = downloaded
    created = await db.scalar(
        insert(ExternalCardPhoto).values(card_id=card.id, origin=origin, jpeg=data)
        .on_conflict_do_nothing().returning(ExternalCardPhoto.card_id)
    )
    if created is None:
        return False
    catalog.changed(db, current, "photo_auto", None, "Получена обложка VK" if origin == "cover" else "Получен аватар VK",
                    "import")
    return True


async def change_photo(db, user, card, data):
    catalog.require_moderator(user)
    if card.kind != "organization" or card.status == "removed":
        raise HTTPException(409, "Редактирование фото недоступно")
    current = await db.get(ExternalCardPhoto, card.id)
    if current is None:
        current = ExternalCardPhoto(card_id=card.id)
        db.add(current)
    current.origin = "manual" if data is not None else "removed"
    current.jpeg = data
    catalog.changed(db, card, "photo_replace" if data is not None else "photo_remove", user.id,
                    "Фото выбрано модератором" if data is not None else "Модератор снял фото", "telegram")
    await db.flush()
