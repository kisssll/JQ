"""Фото из проверенного открытого объявления, отдельно от обложки."""

import asyncio
import re

import httpx
from fastapi import HTTPException
from sqlalchemy import exists, select

from app.core.config import settings
from app.models.external_catalog import ExternalCard, ExternalGalleryPhoto
from app.models.models import Salon
from app.services import external_catalog as catalog
from app.services.external_catalog_photos import VK_GROUPS, allowed_cdn, download_vk_image

MAX_PHOTOS = 8
VK_WALL = "https://api.vk.com/method/wall.getById"
# Личная стена может быть доступна токену, но не обычному посетителю.
PUBLIC_WALL_POST = re.compile(r"https://vk\.com/wall(-[1-9][0-9]{0,18})_([1-9][0-9]{0,18})")
PRIVATE_POST_FIELDS = (
    "access_key", "is_deleted", "deleted_reason", "is_archived", "is_hidden",
    "is_private", "friends_only", "is_friends_only", "is_donut",
)


async def vk_response(http, method, token, **params):
    response = await http.post(method, data={**params, "access_token": token, "v": "5.199"})
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict) and not payload.get("error"):
        return payload.get("response")
    return None


def first_object(items):
    return items[0] if isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict) else {}


def photo_urls(post):
    links = []
    attachments = post.get("attachments")
    for item in attachments if isinstance(attachments, list) else ():
        photo = item.get("photo") if isinstance(item, dict) and item.get("type") == "photo" else None
        if not isinstance(photo, dict) or photo.get("access_key") or photo.get("is_private"):
            continue
        sizes = photo.get("sizes")
        if not isinstance(sizes, list):
            continue
        choices = [
            size for size in sizes if isinstance(size, dict)
            and type(size.get("width")) is int and size["width"] > 0 and allowed_cdn(size.get("url"))
        ]
        if choices:
            url = max(choices, key=lambda size: size["width"])["url"]
            if url not in links:
                links.append(url)
                if len(links) == MAX_PHOTOS:
                    break
    return links


async def vk_gallery(http, source_url, vk_kind, vk_id, token):
    match = PUBLIC_WALL_POST.fullmatch(source_url)
    if not match:
        return []
    wall_id, post_id = map(int, match.groups())
    try:
        # Используем публичность стены и связь автора записи с профилем.
        groups = await vk_response(http, VK_GROUPS, token, group_id=str(-wall_id))
        group = first_object(groups.get("groups") if isinstance(groups, dict) else groups)
        closed = group.get("is_closed")
        if group.get("id") != -wall_id or type(closed) is not int or closed != 0 or group.get("deactivated"):
            return []
        posts = await vk_response(http, VK_WALL, token, posts=f"{wall_id}_{post_id}", copy_history_depth="0")
        post = first_object(posts.get("items") if isinstance(posts, dict) else posts)
        if (post.get("owner_id") != wall_id or post.get("id") != post_id
                or post.get("post_type") != "post" or post.get("can_view") in (False, 0)
                or any(post.get(field) for field in PRIVATE_POST_FIELDS)):
            return []
        if post.get("donut"):
            donut = post["donut"]
            if not isinstance(donut, dict) or donut.get("is_donut") not in (False, 0):
                return []
        author_id = vk_id if vk_kind == "personal" else -vk_id
        author = post.get("from_id")
        if author != author_id and not (
            vk_kind == "personal" and author == wall_id and post.get("signer_id") == author_id
        ):
            return []
        images = await asyncio.gather(*(download_vk_image(http, url) for url in photo_urls(post)))
        return list(dict.fromkeys(image for image in images if image))
    except (httpx.HTTPError, ValueError):
        return []


def photo_entries(card):
    return select(ExternalGalleryPhoto).where(
        ExternalGalleryPhoto.card_id == card.id, ExternalGalleryPhoto.source_url == card.source_url,
    )


async def gallery_entries(db, card):
    if card.status == "removed":
        return []
    return (await db.execute(
        photo_entries(card).with_only_columns(
            ExternalGalleryPhoto.id, ExternalGalleryPhoto.position, ExternalGalleryPhoto.state,
        ).where(ExternalGalleryPhoto.state != "removed").order_by(ExternalGalleryPhoto.position),
    )).all()


async def ensure_vk_gallery(db, card):
    """Кэшируем кадры без допуска к публикации. Решения по одной версии источника неизменны."""
    token = settings.EXTERNAL_CATALOG_VK_WALL_TOKEN
    if not token or card.synthetic or card.status not in {"draft", "published"}:
        return False
    if not PUBLIC_WALL_POST.fullmatch(card.source_url) or await db.scalar(select(photo_entries(card).exists())):
        return False
    source, version = card.source_url, card.version
    try:
        async with asyncio.timeout(7), httpx.AsyncClient(timeout=3, follow_redirects=False) as http:
            downloaded = await vk_gallery(http, source, card.vk_kind, card.vk_id, token)
    except TimeoutError:
        return False
    if not downloaded:
        return False
    current = await catalog.get_card(db, card.id, lock=True)
    if (current.source_url != source or current.version != version
            or await db.scalar(select(photo_entries(current).exists()))):
        return False
    db.add_all(
        ExternalGalleryPhoto(card_id=current.id, source_url=source, position=position, state="candidate", jpeg=image)
        for position, image in enumerate(downloaded, 1)
    )
    catalog.audit(db, current, "gallery_import", None, f"Фото открытого объявления: {len(downloaded)}", "import")
    await db.flush()
    return True


async def decide_photo(db, user, card, position, *, approve, basis):
    catalog.require_moderator(user)
    if card.status not in {"draft", "published"}:
        raise HTTPException(409, "Галерея недоступна для изменения")
    states = ("candidate",) if approve else ("candidate", "approved")
    photo = await db.scalar(photo_entries(card).where(
        ExternalGalleryPhoto.position == position, ExternalGalleryPhoto.state.in_(states),
    ))
    if photo is None:
        raise HTTPException(409, "Фото больше недоступно")
    basis = catalog.require_basis(basis)
    photo.state = "approved" if approve else "removed"
    if not approve:
        photo.jpeg = None
    catalog.changed(db, card, "gallery_approve" if approve else "gallery_remove",
                    user.id, f"Фото №{position} (запись {photo.id}): {basis}", "telegram")
    await db.flush()


async def gallery_image(db, card_id, photo_id, *, moderator=False):
    catalog.gate()
    stmt = select(ExternalGalleryPhoto.jpeg).join(ExternalCard, ExternalCard.id == ExternalGalleryPhoto.card_id).where(
        ExternalCard.id == card_id, ExternalGalleryPhoto.id == photo_id,
        ExternalGalleryPhoto.source_url == ExternalCard.source_url,
    )
    if not settings.EXTERNAL_CATALOG_ALLOW_REAL:
        stmt = stmt.where(ExternalCard.synthetic.is_(True))
    if moderator:
        stmt = stmt.where(ExternalCard.status != "removed", ExternalGalleryPhoto.state != "removed")
    else:
        stmt = stmt.where(
            ExternalCard.status == "published", ExternalGalleryPhoto.state == "approved",
            ~exists().where(Salon.id == ExternalCard.salon_id, Salon.archived_at.is_not(None)),
        )
    return await db.scalar(stmt)
