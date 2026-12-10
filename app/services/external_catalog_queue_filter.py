"""Filter existing, unassigned catalog drafts; never crawl or import VK posts."""

import asyncio
import re
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import func

from app.core.config import settings
from app.models.external_catalog import ExternalCard
from app.services.external_catalog_photos import VK_GROUPS

_HOSTS = {"vk.com", "m.vk.com", "vk.ru", "m.vk.ru", "www.vk.com", "www.vk.ru"}
_NUMERIC = re.compile(r"(?:wall-([1-9][0-9]{0,18})(?:_[1-9][0-9]{0,18})?|(?:club|public|event)([1-9][0-9]{0,18}))", re.I)
_ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,63}")
_UPPER = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯABCDEFGHIJKLMNOPQRSTUVWXYZ"
_LOWER = "абвгдеежзийклмнопрстуфхцчшщъыьэюяabcdefghijklmnopqrstuvwxyz"
_NORMALIZE = str.maketrans(_UPPER + "ё", _LOWER + "е")
_BAD_LINK = "Пришлите ссылку на паблик ВК или на пост на его стене."


def city_key(value):
    normalized = " ".join(value.split())
    if not 1 <= len(normalized) <= 100 or not any(c.isalpha() for c in normalized):
        raise HTTPException(422, "Укажите название города.")
    if not all(c.isalnum() or c in " -–.'’()" for c in normalized):
        raise HTTPException(422, "Укажите название города без ссылки.")
    return normalized.translate(_NORMALIZE)


def public_key(value):
    raw = value.strip()
    if not raw or len(raw) > 400:
        raise HTTPException(422, _BAD_LINK)
    if "://" in raw or "/" in raw:
        try:
            url = urlsplit(raw if "://" in raw else "https://" + raw)
            if (url.scheme not in {"https", "http"} or url.hostname not in _HOSTS or
                url.username is not None or url.password is not None or url.port is not None):
                raise ValueError
            raw = url.path.strip("/")
        except ValueError:
            raise HTTPException(422, _BAD_LINK) from None
    match = _NUMERIC.fullmatch(raw)
    if match:
        gid = int(match[1] or match[2])
        if gid < 9_000_000_000_000_000_000:
            return gid
    elif _ALIAS.fullmatch(raw) and not re.fullmatch(r"(?:id|wall)[0-9_]+", raw, re.I):
        return raw.lower()
    raise HTTPException(422, _BAD_LINK)


async def public_id(value):
    key = public_key(value)
    if isinstance(key, int):
        return key
    token = settings.EXTERNAL_CATALOG_VK_TOKEN or settings.EXTERNAL_CATALOG_VK_WALL_TOKEN
    fallback = "Не удалось определить паблик по короткой ссылке. Пришлите ссылку на пост вида vk.com/wall-123_456."
    if not token:
        raise HTTPException(422, fallback)
    try:
        async with asyncio.timeout(5), httpx.AsyncClient(timeout=3, follow_redirects=False) as http:
            response = await http.post(VK_GROUPS, data={
                "group_id": key, "access_token": token, "v": "5.199",
            })
            response.raise_for_status()
            payload = response.json().get("response")
            groups = payload.get("groups") if isinstance(payload, dict) else payload
            group = groups[0] if isinstance(groups, list) and groups else None
            gid = group.get("id") if isinstance(group, dict) and not group.get("deactivated") else None
            if type(gid) is int and 0 < gid < 9_000_000_000_000_000_000:
                return gid
    except (TimeoutError, httpx.HTTPError, AttributeError, ValueError):
        pass
    raise HTTPException(422, fallback)


def criterion(kind, key):
    if kind == "city":
        city = func.btrim(func.regexp_replace(ExternalCard.city, r"[[:space:]]+", " ", "g"))
        return func.translate(city, _UPPER + "ё", _LOWER + "е") == key
    if kind == "public":
        # A candidate's profile/community is VK id; source_url is the originating wall.
        return ExternalCard.source_url.like(f"https://vk.com/wall-{key}\\_%", escape="\\")
    raise ValueError("Unsupported filter")

