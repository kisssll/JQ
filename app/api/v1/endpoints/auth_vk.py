# app/api/v1/endpoints/auth_vk.py
"""Вход через VK ID (OAuth 2.1 + PKCE). Стал возможен с доменом rrumi.ru и ООО.

Флоу (зеркало Яндекс-входа, но VK ID требует PKCE и device_id):
  /start → генерим одноразовый state + PKCE code_verifier (в Redis), редиректим
  на id.vk.ru/authorize с code_challenge → VK возвращает на /callback с
  code + state + device_id → обмениваем code на access_token (id.vk.ru/oauth2/auth,
  БЕЗ client_secret — публичный клиент, безопасность на code_verifier) → берём
  профиль (oauth2/user_info) → связываем по НОМЕРУ ТЕЛЕФОНА (scope phone,
  номер проверен VK):
  - номер известен нам → вход в существующий аккаунт;
  - номер новый → создаём клиента (пароль случайный, вход через VK или сброс);
  - VK не отдал номер → на обычную регистрацию.

Секреты только в .env; токены VK не логируются и не хранятся — нужны один раз
на время callback'а.
"""
import base64
import hashlib
from html import escape
import logging
import re
import secrets
import uuid
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Depends

from app.core.config import settings
from app.core.limiter import get_redis, limiter
from app.core.security import get_password_hash
from app.db.session import get_db
from app.models.models import User, UserRole
from app.schemas.user import try_normalize_phone
from app.services.auth_redirect import remember_for_oauth, safe_sport_redirect

router = APIRouter()
logger = logging.getLogger(__name__)

AUTH_URL = "https://id.vk.ru/authorize"
TOKEN_URL = "https://id.vk.ru/oauth2/auth"
INFO_URL = "https://id.vk.ru/oauth2/user_info"

# Скоуп: phone обязателен (наша модель телефон-центрична), email — бонус.
# Имя/аватар VK отдаёт в user_info по умолчанию.
SCOPE = "phone email"
_PROOF_COOKIE = "vk_catalog_state"
_CLAIM_PATH = re.compile(r"/external/[0-9]+/claim")
_STATE_TTL = 600  # 10 минут на прохождение флоу


def _redirect_uri(request: Request) -> str:
    """Callback строго на нашем хосте (тот же, что зарегистрирован в кабинете VK)."""
    return f"https://{request.url.netloc}/api/v1/auth/vk/callback"


def _pkce_pair() -> tuple[str, str]:
    """code_verifier (хранится у нас) + code_challenge=S256 (уходит в VK)."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).decode().rstrip("=")
    return verifier, challenge


def _set_auth_cookie(
    response: RedirectResponse, user_id: int, *, vk_oauth_id: int | None = None,
) -> None:
    from app.api.v1.endpoints.auth_web import _set_auth_cookie as _impl

    _impl(response, user_id, vk_oauth_id=vk_oauth_id)


def _vk_web_host() -> str:
    if settings.BEAUTY_HOST:
        return settings.BEAUTY_HOST
    return urlsplit(settings.PUBLIC_BASE_URL).netloc if settings.ENVIRONMENT == "production" else ""


@router.get("/vk/continue", include_in_schema=False)
async def vk_continue(request: Request):
    """Промежуточный документ авторизованного домена для входа из «Спорта»."""
    if not settings.VK_OAUTH_ENABLED or not _vk_web_host() or request.url.netloc != _vk_web_host():
        raise HTTPException(status_code=404)
    target = safe_sport_redirect(request.query_params.get("redirect"))
    start_url = "/api/v1/auth/vk/start?" + urlencode({"redirect": target})
    return HTMLResponse(
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="referrer" content="origin"><title>Вход через VK ID</title></head>'
        '<body><main><p>Переходим к входу через VK ID…</p>'
        f'<a id="vk-continue" href="{escape(start_url, quote=True)}">Продолжить через VK ID</a>'
        '</main><script>window.location.replace(document.getElementById("vk-continue").href);</script>'
        '</body></html>',
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"},
    )


@router.get("/vk/start")
@limiter.limit("10/minute")
async def vk_start(request: Request):
    """Кнопка «Войти с VK ID» ведёт сюда."""
    if not settings.VK_OAUTH_ENABLED:
        return RedirectResponse(url="/login", status_code=302)

    target = request.query_params.get("redirect") or ""
    if target == "/sport" or target.startswith("/sport/"):
        target = safe_sport_redirect(target)
        # Редирект сам по себе не меняет исходный Referer. Сначала
        # открываем документ на домене, зарегистрированном в VK.
        auth_host = _vk_web_host()
        if auth_host and request.url.netloc != auth_host:
            query = urlencode({"redirect": target})
            return RedirectResponse(f"https://{auth_host}/api/v1/auth/vk/continue?{query}", status_code=302)

    state = str(uuid.uuid4())
    verifier, challenge = _pkce_pair()
    r = get_redis()
    # Храним code_verifier по state (он же — CSRF-маркер, одноразовый).
    await r.set(f"oauth:vk:{state}", verifier, ex=_STATE_TTL)
    await remember_for_oauth("vk", state, target)

    params = urlencode({
        "response_type": "code",
        "client_id": settings.VK_CLIENT_ID,
        "scope": SCOPE,
        "redirect_uri": _redirect_uri(request),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    response = RedirectResponse(url=f"{AUTH_URL}?{params}", status_code=302)
    if settings.EXTERNAL_CATALOG_ENABLED and _CLAIM_PATH.fullmatch(target):
        response.set_cookie(_PROOF_COOKIE, state, max_age=_STATE_TTL, httponly=True,
                            secure=settings.COOKIE_SECURE, samesite="lax", path="/api/v1/auth/vk/callback")
    return response


async def _exchange_code(code: str, code_verifier: str, device_id: str, redirect_uri: str) -> str | None:
    """code → access_token (PKCE, без client_secret). None при любом отказе VK."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(TOKEN_URL, data={
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": code_verifier,
            "client_id": settings.VK_CLIENT_ID,
            "device_id": device_id,
            "redirect_uri": redirect_uri,
        })
    if resp.status_code != 200:
        return None
    return resp.json().get("access_token")


async def _fetch_profile(access_token: str) -> dict | None:
    """access_token → объект user {user_id, first_name, last_name, phone, email}."""
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(INFO_URL, data={
            "client_id": settings.VK_CLIENT_ID,
            "access_token": access_token,
        })
    if resp.status_code != 200:
        return None
    return resp.json().get("user")


@router.get("/vk/callback")
@limiter.limit("10/minute")
async def vk_callback(
    request: Request,
    code: str = "",
    state: str = "",
    device_id: str = "",
    db: AsyncSession = Depends(get_db),
):
    if not settings.VK_OAUTH_ENABLED:
        from app.services.auth_redirect import failure_page_url

        return RedirectResponse(
            url=await failure_page_url("vk", state, "vk"),
            status_code=302,
        )

    # state одноразовый: нет в Redis (истёк/подделан/повторён) — отказ.
    # Значение = PKCE code_verifier для обмена кода.
    r = get_redis()
    verifier = await r.getdel(f"oauth:vk:{state}") if state else None
    if not verifier:
        from app.services.auth_redirect import failure_page_url

        return RedirectResponse(
            url=await failure_page_url("vk", state, "vk"),
            status_code=302,
        )

    if not code or not device_id:
        from app.services.auth_redirect import failure_page_url

        return RedirectResponse(
            url=await failure_page_url("vk", state, "vk"),
            status_code=302,
        )

    if isinstance(verifier, bytes):
        verifier = verifier.decode()

    token = await _exchange_code(code, verifier, device_id, _redirect_uri(request))
    profile = await _fetch_profile(token) if token else None
    if not profile:
        from app.services.auth_redirect import failure_page_url

        return RedirectResponse(
            url=await failure_page_url("vk", state, "vk"),
            status_code=302,
        )

    phone = try_normalize_phone(str(profile.get("phone") or ""))
    if not phone:
        # VK не отдал номер — наша модель телефон-центрична, без него аккаунт
        # не завести. Отправляем на обычную регистрацию.
        from app.services.auth_redirect import failure_page_url

        return RedirectResponse(
            url=await failure_page_url(
                "vk", state, "vk_no_phone", register=True,
            ),
            status_code=302,
        )

    from urllib.parse import urlencode, urlsplit
    from app.services.auth_redirect import pop_for_oauth

    user = (await db.execute(select(User).where(User.phone == phone))).scalar_one_or_none()
    redirect = None
    if user is None or user.is_guest:
        redirect = await pop_for_oauth("vk", state)
        path = urlsplit(redirect).path
        if path == "/sport/sparta" or path.startswith("/sport/sparta/"):
            return RedirectResponse(
                url="/sport/register?" + urlencode({"error": "sparta_vk_signup", "redirect": redirect}),
                status_code=302,
            )
    if user is None:
        display_name = " ".join(
            p for p in (profile.get("first_name"), profile.get("last_name")) if p
        ).strip()[:100]
        user = User(
            phone=phone,
            full_name=display_name or None,
            # Пароль никому не известен: вход — через VK либо сброс.
            hashed_password=get_password_hash(secrets.token_hex(32)),
            role=UserRole.CLIENT,
            is_active=True,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)

    # Почта из профиля VK (scope email) — канал уведомлений для тех, кто не
    # подключал мессенджер (см. services/notify_channel.py).
    from app.services.notify_channel import adopt_oauth_email
    await adopt_oauth_email(db, user, profile.get("email"))

    # Кто это во ВК — чтобы бот сообщества узнал человека по первому же
    # сообщению и привязал без кода. Сбой не должен ломать вход.
    try:
        from app.services.vk_link import remember_vk_user

        await remember_vk_user(db, user, profile.get("user_id"))
    except Exception:
        logger.exception("vk: vk_user_id не сохранён для user=%s", user.id)
        await db.rollback()
        await db.refresh(user)

    if not user.is_active:
        from app.services.auth_redirect import failure_page_url

        return RedirectResponse(
            url=await failure_page_url("vk", state, "locked"),
            status_code=302,
        )

    target = redirect or await pop_for_oauth("vk", state)
    if user.admin_onboarding_step:
        target = "/first-login"
    response = RedirectResponse(url=target, status_code=302)
    vk_oauth_id = None
    if settings.EXTERNAL_CATALOG_ENABLED and _CLAIM_PATH.fullmatch(target):
        if request.cookies.get(_PROOF_COOKIE) == state:
            raw_id = str(profile.get("user_id") or "")
            if re.fullmatch(r"[1-9][0-9]{0,18}", raw_id):
                vk_oauth_id = int(raw_id)
        response.delete_cookie(_PROOF_COOKIE, path="/api/v1/auth/vk/callback")
    _set_auth_cookie(response, user.id, vk_oauth_id=vk_oauth_id)
    return response
