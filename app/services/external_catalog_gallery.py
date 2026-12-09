"""Фото из проверенного открытого объявления, отдельно от обложки."""

import asyncio
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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
_PUBLIC_PHOTO = re.compile(r"https://vk\.com/photo-?[1-9][0-9]{0,18}_[1-9][0-9]{0,18}")
_CDN_RESIZE = {"as", "cs", "quality", "size", "type"}
_SAFE_CDN_VALUE = re.compile(r"[a-zA-Z0-9_,x.-]{1,256}")
_SAFE_CDN_HOST = re.compile(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+")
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


def _photo_sizes(post, *, include_keyed=False):
    private_fields = PRIVATE_POST_FIELDS if not include_keyed else tuple(
        field for field in PRIVATE_POST_FIELDS if field != "access_key"
    )
    attachments = post.get("attachments")
    for item in attachments if isinstance(attachments, list) else ():
        photo = item.get("photo") if isinstance(item, dict) and item.get("type") == "photo" else None
        if (not isinstance(photo, dict) or photo.get("can_view") in (False, 0)
                or any(photo.get(field) for field in private_fields)):
            continue
        sizes = photo.get("sizes")
        if not isinstance(sizes, list):
            continue
        choices = [
            size for size in sizes if isinstance(size, dict)
            and type(size.get("width")) is int and size["width"] > 0 and allowed_cdn(size.get("url"))
        ]
        if choices:
            yield photo, sorted(choices, key=lambda size: size["width"], reverse=True)


def photo_urls(post):
    links = []
    for _, choices in _photo_sizes(post):
        url = choices[0]["url"]
        if url not in links:
            links.append(url)
            if len(links) == MAX_PHOTOS:
                break
    return links


def public_image_url(url):
    """Публичный адрес ресурса VK, без параметров доступа и аналитики."""
    if not allowed_cdn(url) or len(url) > 4096 or not url.isascii() or any(
        ord(char) <= 32 or ord(char) == 127 or char == "\\" for char in url
    ):
        return None
    parsed = urlsplit(url)
    if not _SAFE_CDN_HOST.fullmatch(parsed.hostname) or not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return None
    query = [(key, value) for key, value in parse_qsl(parsed.query) if
             key in _CDN_RESIZE and _SAFE_CDN_VALUE.fullmatch(value)]
    return urlunsplit(("https", parsed.hostname, parsed.path, urlencode(query), ""))


def is_vk_target(url):
    return isinstance(url, str) and bool(_PUBLIC_PHOTO.fullmatch(url) or PUBLIC_WALL_POST.fullmatch(url))


def photo_references(post, source_url, *, public_keyed_images=frozenset()):
    """Предпросмотр из CDN, переход на фотографию или исходный пост VK."""
    if not isinstance(source_url, str) or not PUBLIC_WALL_POST.fullmatch(source_url):
        return []
    references, seen = [], set()
    for photo, choices in _photo_sizes(post, include_keyed=bool(public_keyed_images)):
        keyed = bool(photo.get("access_key"))
        image = next((url for size in choices if (url := public_image_url(size["url"]))
                      and (not keyed or url in public_keyed_images)), None)
        if not image or image in seen:
            continue
        target = source_url
        owner_id, photo_id = photo.get("owner_id"), photo.get("id")
        if type(owner_id) is int and type(photo_id) is int:
            individual = f"https://vk.com/photo{owner_id}_{photo_id}"
            if _PUBLIC_PHOTO.fullmatch(individual):
                target = individual
        seen.add(image)
        references.append((image, target))
        if len(references) == MAX_PHOTOS:
            break
    return references


async def _verified_vk_post(http, source_url, vk_kind, vk_id, token):
    match = PUBLIC_WALL_POST.fullmatch(source_url)
    if not match:
        return None
    wall_id, post_id = map(int, match.groups())
    try:
        # Используем публичность стены и связь автора записи с профилем.
        groups = await vk_response(http, VK_GROUPS, token, group_id=str(-wall_id))
        group = first_object(groups.get("groups") if isinstance(groups, dict) else groups)
        closed = group.get("is_closed")
        if group.get("id") != -wall_id or type(closed) is not int or closed != 0 or group.get("deactivated"):
            return None
        posts = await vk_response(http, VK_WALL, token, posts=f"{wall_id}_{post_id}", copy_history_depth="0")
        post = first_object(posts.get("items") if isinstance(posts, dict) else posts)
        if (post.get("owner_id") != wall_id or post.get("id") != post_id
                or post.get("post_type") != "post" or post.get("can_view") in (False, 0)
                or any(post.get(field) for field in PRIVATE_POST_FIELDS)):
            return None
        if post.get("donut"):
            donut = post["donut"]
            if not isinstance(donut, dict) or donut.get("is_donut") not in (False, 0):
                return None
        author_id = vk_id if vk_kind == "personal" else -vk_id
        author = post.get("from_id")
        if author != author_id and not (
            vk_kind == "personal" and author == wall_id and post.get("signer_id") == author_id
        ):
            return None
        return post
    except (httpx.HTTPError, ValueError):
        return None


async def vk_gallery(http, source_url, vk_kind, vk_id, token):
    post = await _verified_vk_post(http, source_url, vk_kind, vk_id, token)
    if not post:
        return []
    images = await asyncio.gather(*(download_vk_image(http, url) for url in photo_urls(post)))
    return list(dict.fromkeys(image for image in images if image))


async def public_cdn_preview(http, image):
    """Проверяем анонимные заголовки CDN; не используем ключ и не читаем тело."""
    if not image or public_image_url(image) != image:
        return False
    try:
        # Не наследуем cookies, авторизацию или Referer клиента API.
        request = httpx.Request("GET", image, headers={"Range": "bytes=0-31"})
        response = await http.send(request, stream=True, auth=None, follow_redirects=False)
        try:
            content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            return response.status_code in {200, 206} and content_type in {
                "image/jpeg", "image/png", "image/webp", "image/gif", "image/avif",
            }
        finally:
            await response.aclose()
    except (httpx.HTTPError, ValueError):
        return False


async def checked_photo_references(http, post, source_url):
    probes = []
    for photo, choices in _photo_sizes(post, include_keyed=True):
        if not photo.get("access_key"):
            continue
        image = next((url for size in choices if (url := public_image_url(size["url"]))), None)
        if image and image not in probes:
            probes.append(image)
        if len(probes) == MAX_PHOTOS:
            break
    checks = await asyncio.gather(*(public_cdn_preview(http, image) for image in probes))
    accepted = {image for image, ok in zip(probes, checks) if ok}
    return photo_references(post, source_url, public_keyed_images=accepted)


async def vk_gallery_references(http, source_url, vk_kind, vk_id, token):
    post = await _verified_vk_post(http, source_url, vk_kind, vk_id, token)
    return await checked_photo_references(http, post, source_url) if post else []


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
            ExternalGalleryPhoto.vk_image_url, ExternalGalleryPhoto.vk_target_url,
        ).where(ExternalGalleryPhoto.state != "removed").order_by(ExternalGalleryPhoto.position),
    )).all()


async def ensure_vk_gallery(db, card):
    """Сохраняем кандидатов без допуска; в новой очереди храним только ссылки VK."""
    token = settings.EXTERNAL_CATALOG_VK_WALL_TOKEN
    if not token or card.synthetic or card.status not in {"draft", "published"}:
        return False
    if not PUBLIC_WALL_POST.fullmatch(card.source_url) or await db.scalar(select(photo_entries(card).exists())):
        return False
    source, version = card.source_url, card.version
    references_only = card.lead_finder_review
    fetch = vk_gallery_references if references_only else vk_gallery
    try:
        async with asyncio.timeout(7), httpx.AsyncClient(timeout=3, follow_redirects=False) as http:
            candidates = await fetch(http, source, card.vk_kind, card.vk_id, token)
    except TimeoutError:
        return False
    if not candidates:
        return False
    current = await catalog.get_card(db, card.id, lock=True)
    if (current.source_url != source or current.version != version or current.lead_finder_review != references_only
            or await db.scalar(select(photo_entries(current).exists()))):
        return False
    if references_only:
        rows = ({"vk_image_url": image, "vk_target_url": target} for image, target in candidates)
    else:
        rows = ({"jpeg": image} for image in candidates)
    db.add_all(
        ExternalGalleryPhoto(card_id=current.id, source_url=source, position=position, state="candidate", **media)
        for position, media in enumerate(rows, 1)
    )
    catalog.audit(db, current, "gallery_import", None, f"Фото открытого объявления: {len(candidates)}", "import")
    await db.flush()
    return True


async def decide_photo(db, user, card, position, *, approve, basis):
    catalog.require_card_editor(user, card)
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
        photo.jpeg = photo.vk_image_url = photo.vk_target_url = None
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
