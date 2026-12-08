"""Привязка подтверждения телефона к вкладке регистрации и браузеру."""
import re
import secrets
from collections.abc import Mapping
from hashlib import sha256

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

from app.core.config import settings
from app.web.pages.register import render_register_page


FLOW_HEADER = "X-Registration-Flow"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")


def _cookie_name() -> str:
    return ("__Host-" if settings.COOKIE_SECURE else "") + "rumi-register"


def page_response(
    request: Request, *, values: Mapping[str, str] | None = None, sport_route: bool = False,
    status_code: int = 200,
) -> HTMLResponse:
    response = HTMLResponse(
        render_register_page(request, values=values, sport_route=sport_route), status_code=status_code,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"},
    )
    if not _TOKEN.fullmatch(request.cookies.get(_cookie_name(), "")):
        response.set_cookie(
            _cookie_name(), secrets.token_urlsafe(24), httponly=True,
            secure=settings.COOKIE_SECURE, samesite="lax", path="/",
        )
    return response


def registration_context(request: Request) -> str:
    flow = request.headers.get(FLOW_HEADER, "")
    browser = request.cookies.get(_cookie_name(), "")
    scheme = "https" if settings.COOKIE_SECURE else request.url.scheme
    origin = f"{scheme}://{request.url.netloc}"
    if not _TOKEN.fullmatch(flow) or not _TOKEN.fullmatch(browser) or request.headers.get("origin") != origin:
        raise HTTPException(403, "Откройте форму регистрации заново в этом браузере.")
    return sha256(f"{origin}\n{browser}\n{flow}".encode()).hexdigest()
