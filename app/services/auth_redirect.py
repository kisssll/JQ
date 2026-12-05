# app/services/auth_redirect.py
"""Куда вернуть человека после входа или регистрации.

Человек приходит на вход не сам по себе, а откуда-то: со страницы подключения
тарифа, с записи в салон. Раньше регистрация и вход через Яндекс/VK всегда
вели в /profile, и эта страница терялась — вместе с выбранным тарифом и
метками рекламы в адресе.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

_TTL_SECONDS = 600   # как и state OAuth: столько живёт вход через провайдера
_SPORT_RETURN_TTL_SECONDS = 3600


def safe_redirect(target: Optional[str]) -> str:
    """Только относительный адрес этого сайта — защита от open redirect.
    Пустая строка, если адрес не годится."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return ""
    return target


def safe_sport_redirect(target: Optional[str]) -> str:
    """Keep redirects inside /sport, including after URL path normalization."""
    target = safe_redirect(target)
    path = target.split("?", 1)[0].split("#", 1)[0]
    if path != "/sport" and not path.startswith("/sport/"):
        return "/sport"
    decoded_path = unquote(target).split("?", 1)[0].split("#", 1)[0]
    segments = decoded_path.split("/")
    if "\\" in decoded_path or "//" in decoded_path or any(
        segment in {".", ".."} for segment in segments
    ):
        return "/sport"
    return target


def sport_guest_booking(target: Optional[str]) -> str:
    """Ссылка на пробную без привязки к участнику из чужого кабинета."""
    target = urlsplit(safe_sport_redirect(target))
    match = re.fullmatch(r"/sport/([a-z0-9-]+)/(book|schedule|account)/?", target.path)
    if not match or match[1] != "sparta":
        return ""
    query = dict(parse_qsl(target.query))
    if match[2] == "account" and query.get("from") != "schedule":
        return ""
    fields = ("sessionId", "date", "time", "gym", "coach", "discipline")
    params = {key: query[key] for key in fields if query.get(key)}
    params["kind"] = "Пробное"
    return f"/sport/{match[1]}/book?{urlencode(params)}"


def _key(provider: str, state: str) -> str:
    return f"oauth:{provider}:redirect:{state}"


async def remember_for_oauth(provider: str, state: str, target: Optional[str]) -> None:
    """Запомнить адрес возврата на время входа через провайдера. Сбой Redis
    не мешает входу: человек просто попадёт в профиль, как раньше."""
    target = safe_redirect(target)
    if not target:
        return
    from app.core.limiter import get_redis

    try:
        # Цель записи нужна и при просроченном OAuth state. Срок входа
        # определяется отдельно ключом провайдера.
        ttl = _SPORT_RETURN_TTL_SECONDS if target == "/sport" or target.startswith("/sport/") else _TTL_SECONDS
        await get_redis().set(_key(provider, state), target, ex=ttl)
    except Exception:
        pass


async def pop_for_oauth(provider: str, state: str, default: str = "/profile") -> str:
    from app.core.limiter import get_redis

    try:
        value = await get_redis().getdel(_key(provider, state))
    except Exception:
        value = None
    if isinstance(value, bytes):
        value = value.decode()
    return safe_redirect(value) or default


async def failure_page_url(
    provider: str,
    state: str,
    error: str,
    *,
    register: bool = False,
) -> str:
    """Вернуть OAuth-ошибку в тот же спортивный или общий auth-поток."""
    target = await pop_for_oauth(provider, state, default="")
    sport = target == "/sport" or target.startswith("/sport/")
    if sport:
        target = safe_sport_redirect(target)
    page = (
        "/sport/register" if register else "/sport/login"
    ) if sport else (
        "/register" if register else "/login"
    )
    params = {"error": error}
    if target:
        params["redirect"] = target
    return f"{page}?{urlencode(params)}"
