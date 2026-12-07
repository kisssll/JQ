"""Вход через MAX завершается на хосте, на котором его начали."""
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from redis.exceptions import RedisError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth_web import _set_auth_cookie
from app.core.config import settings
from app.core.limiter import limiter
from app.db.session import get_db
from app.models.models import User
from app.schemas.user import try_normalize_phone
from app.services import max_login
from app.services.auth_redirect import safe_redirect, safe_sport_redirect
from app.web.pages.login_max import login_url, render_max_login

router = APIRouter(include_in_schema=False)
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}
_UNAVAILABLE = "Вход через MAX временно недоступен. Попробуйте ещё раз."


def _login_path(request: Request) -> str:
    return "/sport/login" if request.url.path.startswith("/sport/") else "/login"


def _target(login_path: str, target: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in target):
        target = ""
    if login_path == "/sport/login":
        return safe_sport_redirect(target)
    path = unquote(target.split("?", 1)[0].split("#", 1)[0])
    segments = path.split("/")
    if path.startswith("//") or "\\" in path or segments[1:2] == ["sport"] or any(
        segment in {".", ".."} for segment in segments
    ):
        return "/"
    return safe_redirect(target) or "/"


def _context(request: Request, login_path: str) -> str:
    return request.url.netloc + login_path


def _proof_cookie(login_path: str) -> str:
    prefix = "__Host-" if settings.COOKIE_SECURE else ""
    suffix = "sport" if login_path == "/sport/login" else "beauty"
    return f"{prefix}rumi-max-login-{suffix}"


def _bot_url() -> str:
    url = max_login.bot_url()
    if not url:
        raise HTTPException(404)
    return url


def _require_origin(request: Request) -> None:
    scheme = "https" if settings.COOKIE_SECURE else request.url.scheme
    if request.headers.get("origin") != f"{scheme}://{request.url.netloc}":
        raise HTTPException(403, "Откройте форму входа на сайте Руми.")


def _page(path: str, target: str, bot_url: str, **kwargs) -> HTMLResponse:
    return HTMLResponse(render_max_login(path, target, bot_url, **kwargs), headers=_HEADERS)


@router.get("/login/max")
@router.get("/sport/login/max")
async def max_login_page(request: Request, redirect: str = ""):
    path = _login_path(request)
    return _page(path, _target(path, redirect), _bot_url())


@router.post("/login/max/start")
@router.post("/sport/login/max/start")
@limiter.limit("10/minute")
async def start(request: Request, phone: str = Form(...), redirect: str = Form("")):
    url = _bot_url()
    _require_origin(request)
    path = _login_path(request)
    target = _target(path, redirect)
    normalized = try_normalize_phone(phone)
    if not normalized:
        return _page(path, target, url, error="Проверьте номер телефона.")
    try:
        code, proof = await max_login.start(normalized, _context(request, path), target)
    except RedisError:
        return _page(path, target, url, error=_UNAVAILABLE)

    response = _page(path, target, url, code=code)
    response.set_cookie(
        _proof_cookie(path), proof, max_age=max_login.TTL, httponly=True,
        secure=settings.COOKIE_SECURE, samesite="strict", path="/",
    )
    return response


@router.post("/login/max/finish")
@router.post("/sport/login/max/finish")
@limiter.limit("30/minute")
async def finish(
    request: Request,
    code: str = Form(...),
    cancel: bool = Form(False),
    redirect: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    url = _bot_url()
    _require_origin(request)
    path = _login_path(request)
    cookie = _proof_cookie(path)
    fallback = _target(path, redirect)
    try:
        record = await max_login.consume(
            code, request.cookies.get(cookie, ""), _context(request, path), cancel=cancel,
        )
    except RedisError:
        return _page(path, fallback, url, code=code, error=_UNAVAILABLE)
    if record is None:
        return RedirectResponse(login_url(path, fallback, "max_expired"), 303, headers=_HEADERS)

    target = record["target"]
    if cancel:
        response = RedirectResponse(login_url(path, target), 303, headers=_HEADERS)
    elif not record.get("confirmed"):
        return _page(path, target, url, code=code, error="Подтвердите номер в чате с ботом MAX.")
    else:
        user, error = await _find_account(db, record["phone"], record["chat_id"])
        destination = (
            "/first-login" if user and user.admin_onboarding_step
            else target if user else login_url(path, target, error)
        )
        response = RedirectResponse(destination, 303, headers=_HEADERS)
        if user:
            _set_auth_cookie(response, user.id)

    response.delete_cookie(cookie, path="/", httponly=True, secure=settings.COOKIE_SECURE, samesite="strict")
    return response


async def _find_account(db: AsyncSession, phone: str, chat_id: int) -> tuple[User | None, str]:
    candidates = (await db.scalars(select(User).where(or_(User.phone == phone, User.max_chat_id == chat_id)))).all()
    account = next((user for user in candidates if user.phone == phone), None)
    if any(user.max_chat_id == chat_id and user is not account for user in candidates):
        return None, "max_conflict"
    if account is None or account.is_guest:
        return None, "max_no_account"
    if account.max_chat_id not in {None, chat_id}:
        return None, "max_conflict"
    if not account.is_active:
        return None, "max_inactive"
    return account, ""
