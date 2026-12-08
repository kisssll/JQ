# app/api/v1/endpoints/auth_web.py
from urllib.parse import quote
from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db
from app.models.models import User, UserRole, ConsentDocument
from app.schemas.user import try_normalize_phone
from app.core.config import settings
from app.core.security import (
    create_access_token,      # единая функция для JWT
    get_password_hash,
    verify_password,
    needs_rehash,
    validate_password_strength,
)
from app.core.limiter import (
    limiter,
    is_account_locked,
    otp_send_allowed,
    register_login_failure,
    reset_login_failures,
)
from app.services import otp
from app.services.consent_service import add_consents
from app.services import password_reset
from app.services.auth_redirect import safe_redirect, safe_sport_redirect
from app.web.registration import FLOW_HEADER, page_response, registration_context
from app.web.auth import get_admin_onboarding_user

router = APIRouter()

def _safe_redirect(target: str) -> str:
    """Защита от open redirect."""
    if not target or not target.startswith("/") or target.startswith("//"):
        return "/"
    return target


def _sport_redirect(target: str) -> str:
    return safe_sport_redirect(target)

def _set_auth_cookie(
    response: RedirectResponse, user_id: int, *, vk_oauth_id: int | None = None,
) -> None:
    """Устанавливает cookie с JWT-токеном (используя create_access_token из security)."""
    token = create_access_token(user_id, vk_oauth_id=vk_oauth_id)
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        samesite="lax",
        path="/",
    )


@router.post("/login-web")
@limiter.limit("5/minute")  # лимит по IP

async def login_web(
    request: Request,
    phone: str = Form(...),
    password: str = Form(...),
    redirect: str = Form("/"),
    auth_variant: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Вход через веб-форму."""
    sport_flow = auth_variant == "sport"
    redirect = _sport_redirect(redirect) if sport_flow else _safe_redirect(redirect)
    login_path = "/sport/login" if sport_flow else "/login"
    norm_phone = try_normalize_phone(phone)
    lookup_phone = norm_phone or phone
    keep_phone = quote(lookup_phone)

    if norm_phone and await is_account_locked(norm_phone):
        return RedirectResponse(
            url=f"{login_path}?error=locked&redirect={quote(redirect)}&phone={keep_phone}",
            status_code=302,
        )

    result = await db.execute(select(User).where(User.phone == lookup_phone))
    user = result.scalar_one_or_none()

    if not user or not verify_password(password, user.hashed_password):
        if norm_phone:
            await register_login_failure(norm_phone)
        return RedirectResponse(
            url=f"{login_path}?error=1&redirect={quote(redirect)}&phone={keep_phone}",
            status_code=302,
        )

    # Деактивированный аккаунт (мягкое удаление / блокировка админом) не пускаем —
    # иначе is_active=False ничего не значит на веб-пути (см. deps.get_current_user).
    if not user.is_active:
        return RedirectResponse(
            url=f"{login_path}?error=locked&redirect={quote(redirect)}&phone={keep_phone}",
            status_code=302,
        )

    if norm_phone:
        await reset_login_failures(norm_phone)

    # Бесшовная миграция старого хеша на Argon2id
    if needs_rehash(user.hashed_password):
        user.hashed_password = get_password_hash(password)
        await db.commit()

    destination = "/first-login" if user.admin_onboarding_step else redirect
    response = RedirectResponse(url=destination, status_code=302)
    _set_auth_cookie(response, user.id)
    return response


@router.post("/admin-onboarding/consent")
async def accept_admin_onboarding_consents(
    request: Request,
    pd_consent: str = Form(""),
    terms_accepted: str = Form(""),
    business_offer: str = Form(""),
    legal_version: str = Form(""),
    business_offer_version: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    user = await get_admin_onboarding_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    if user.admin_onboarding_step != "consent":
        return RedirectResponse("/first-login", status_code=303)

    from app.models.models import UserRole
    from app.web.pages.legal import BUSINESS_OFFER_VERSION, LEGAL_VERSION

    if legal_version != LEGAL_VERSION:
        return RedirectResponse("/first-login?error=documents", status_code=303)
    if pd_consent != "1" or terms_accepted != "1":
        return RedirectResponse("/first-login?error=consent", status_code=303)
    versions = [
        (ConsentDocument.PD_CONSENT, LEGAL_VERSION),
        (ConsentDocument.TERMS, LEGAL_VERSION),
    ]
    if user.has_role(UserRole.BUSINESS):
        if business_offer_version != BUSINESS_OFFER_VERSION:
            return RedirectResponse("/first-login?error=documents", status_code=303)
        if business_offer != "1":
            return RedirectResponse("/first-login?error=consent", status_code=303)
        versions.append((ConsentDocument.OFFER, BUSINESS_OFFER_VERSION))

    add_consents(
        db, versions=versions, source="admin_onboarding",
        user_id=user.id, phone=user.phone, request=request,
    )
    user.admin_onboarding_step = "password"
    await db.commit()
    return RedirectResponse("/first-login", status_code=303)


@router.post("/admin-onboarding/password")
async def change_admin_onboarding_password(
    request: Request,
    temporary_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    user = await get_admin_onboarding_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    if user.admin_onboarding_step != "password":
        return RedirectResponse("/first-login", status_code=303)
    if not verify_password(temporary_password, user.hashed_password):
        return RedirectResponse("/first-login?error=password", status_code=303)
    if new_password != confirm_password:
        return RedirectResponse("/first-login?error=password", status_code=303)
    try:
        validate_password_strength(new_password)
    except ValueError:
        return RedirectResponse("/first-login?error=password", status_code=303)

    user.hashed_password = get_password_hash(new_password)
    user.admin_onboarding_step = "messengers"
    await db.commit()
    return RedirectResponse("/first-login", status_code=303)


@router.post("/admin-onboarding/finish")
async def finish_admin_onboarding(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_admin_onboarding_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    if user.admin_onboarding_step != "messengers":
        return RedirectResponse("/first-login", status_code=303)
    user.admin_onboarding_step = None
    await db.commit()
    return RedirectResponse("/profile", status_code=303)


@router.post("/register-web")
# Лимит по IP: у формы регистрации его не было вовсе, и двойное нажатие
# обрабатывалось дважды в полную силу (инцидент 04.09.2026). Порог
# щадящий — за одним IP может сидеть целый салон.
@limiter.limit("10/minute")
async def register_web(
    request: Request,
    phone: str = Form(...),
    password: str = Form(...),
    password_confirmation: str = Form(""),
    full_name: str = Form(""),
    last_name: str = Form(""),
    first_name: str = Form(""),
    patronymic: str = Form(""),
    no_patronymic: bool = Form(False),
    structured_name: bool = Form(False),
    request_id: str = Form(""),
    code: str = Form(""),
    pd_consent: str = Form(""),
    consent_version: str = Form(""),
    redirect: str = Form(""),
    auth_variant: str = Form(""),
    classic: bool = Form(False),
    db: AsyncSession = Depends(get_db),
):
    """Роль назначает сервер. Оба варианта формы требуют одноразового подтверждения."""
    context = registration_context(request) if FLOW_HEADER in request.headers else ""
    norm_phone = try_normalize_phone(phone)
    sport_flow = auth_variant == "sport"
    register_path = "/sport/register" if sport_flow else "/register"
    # Куда вернуть после регистрации. Раньше адрес игнорировался и человек
    # всегда попадал в /profile — пришедший со страницы подключения тарифа
    # терял её вместе с выбранным тарифом и метками рекламы.
    if sport_flow:
        redirect = _sport_redirect(redirect)
    elif redirect:
        redirect = safe_redirect(redirect) or "/"
    sparta_signup = sport_flow and redirect.startswith("/sport/sparta/")
    name_parts = (last_name.strip(), first_name.strip(), "" if no_patronymic else patronymic.strip())
    if structured_name:
        full_name = " ".join(part for part in name_parts if part)

    def error(reason: str, status_code: int = 422):
        if context:
            return JSONResponse({"error": reason}, status_code, headers={"Cache-Control": "no-store"})
        if classic and structured_name:
            # Вернуть введённое в теле страницы, чтобы ФИО и телефон не попали в URL.
            return page_response(request, values={
                "form": "classic", "error": reason, "redirect": redirect, "phone": phone,
                "last_name": last_name, "first_name": first_name, "patronymic": patronymic,
                "no_patronymic": "1" if no_patronymic else "0",
            }, sport_route=sport_flow, status_code=status_code)
        suffix = "&form=classic" if classic else ""
        if redirect:
            suffix += f"&redirect={quote(redirect, safe='')}"
        return RedirectResponse(f"{register_path}?error={reason}{suffix}", status_code=302)

    if norm_phone is None:
        return error("bad_phone")
    if structured_name and len(full_name) > 100:
        return error("bad_full_name")
    if sparta_signup and (
        len(full_name.split()) < 2 or len(full_name.strip()) > 100
        or structured_name and (not all(name_parts[:2]) or not (name_parts[2] or no_patronymic))
    ):
        return error("bad_full_name")

    # Согласие на обработку ПДн обязательно: без него нельзя создавать учётную
    # запись, потому что сама регистрация и есть сбор персональных данных.
    if pd_consent != "1":
        return error("no_consent")

    if context and password != password_confirmation:
        return error("password_mismatch")

    try:
        validate_password_strength(password)
    except ValueError:
        return error("weak_password")

    existing = await db.scalar(select(User).where(User.phone == norm_phone).with_for_update())
    # Реальный аккаунт с этим номером блокирует регистрацию; гостя (создан
    # гостевой записью) — не блокируем, «заберём» после верификации ниже.
    if existing is not None and not existing.is_guest:
        return error("phone_exists", 409)

    # При выключенном OTP (нет каналов) поля подтверждения не требуем вовсе —
    # страница их и не показывает; verify_code в этом режиме всегда True.
    # Требуем только request_id: код нужен лишь СМС-каналу, для Telegram
    # его нет по устройству — какой канал и что проверять, решает verify_code.
    if settings.OTP_ENABLED and not request_id:
        return error("no_code")

    try:
        if context:
            code_valid = await otp.consume_registration(context, request_id, norm_phone)
        else:
            code_valid = await otp.verify_code(request_id, code, norm_phone)
    except otp.OTPError:
        return error("otp_unavailable", 503)

    if not code_valid:
        return error("bad_code")

    if existing is not None:
        # Гость «забирается»: апгрейд до полноценного аккаунта. Гостевые брони
        # (client_id=existing.id) остаются за ним.
        user = existing
        user.full_name = full_name or user.full_name
        user.hashed_password = get_password_hash(password)
        user.is_guest = False
        user.is_active = True
    else:
        user = User(
            phone=norm_phone,
            full_name=full_name,
            hashed_password=get_password_hash(password),
            role=UserRole.CLIENT,
            is_active=True,
        )
        db.add(user)
    try:
        await db.flush()
        user_id = user.id
        add_consents(
            db, versions=[(ConsentDocument.PD_CONSENT, consent_version)],
            source="register", user_id=user_id, phone=norm_phone, request=request,
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if await db.scalar(select(User.id).where(User.phone == norm_phone)) is not None:
            return error("phone_exists", 409)
        raise

    from app.services.notify_channel import bind_after_verification
    await db.refresh(user)
    await bind_after_verification(db, user, norm_phone)

    if sport_flow and redirect.rstrip("/") == "/sport/sparta/account":
        redirect = "/sport/sparta/account?section=athletes"
    target = redirect or "/profile"
    if context:
        response = JSONResponse({"redirect": target}, headers={"Cache-Control": "no-store"})
    else:
        response = RedirectResponse(url=target, status_code=302)
    _set_auth_cookie(response, user_id)
    return response

@router.post("/forgot-password")
@limiter.limit("5/minute")
async def forgot_password_web(
    request: Request,
    phone: str = Form(...),
    auth_variant: str = Form(""),
    redirect: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """«Забыли пароль»: выпускает токен и шлёт ссылку по каналам пользователя.

    Ответ ОДИНАКОВ для любого номера — существование аккаунта не раскрываем
    (анти-перебор). Поверх IP-лимита — бюджет попыток на номер (тот же,
    что у OTP: каналы разные, защита одна).
    """
    norm_phone = try_normalize_phone(phone)
    sport_flow = auth_variant == "sport"
    done_path = "/sport/forgot-password" if sport_flow else "/forgot-password"
    redirect_suffix = (
        f"&redirect={quote(_sport_redirect(redirect), safe='')}"
        if sport_flow else ""
    )
    done_url = f"{done_path}?sent=1{redirect_suffix}"

    if norm_phone is None:
        return RedirectResponse(url=done_url, status_code=302)
    if not await otp_send_allowed(norm_phone):
        return RedirectResponse(url=done_url, status_code=302)

    user = (
        await db.execute(select(User).where(User.phone == norm_phone))
    ).scalar_one_or_none()
    if user and user.is_active:
        token = await password_reset.issue_token(user)
        await password_reset.deliver(
            user,
            token,
            (settings.SPORT_HOST if sport_flow else settings.BEAUTY_HOST) or request.url.netloc,
            sport=sport_flow,
            redirect=_sport_redirect(redirect) if sport_flow else "/sport",
        )

    return RedirectResponse(url=done_url, status_code=302)


@router.post("/reset-password")
@limiter.limit("10/minute")
async def reset_password_web(
    request: Request,
    token: str = Form(...),
    password: str = Form(...),
    auth_variant: str = Form(""),
    redirect: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Смена пароля по одноразовому токену из ссылки (TG/email)."""
    sport_flow = auth_variant == "sport"
    reset_path = "/sport/reset-password" if sport_flow else "/reset-password"
    login_path = "/sport/login" if sport_flow else "/login"
    redirect_suffix = (
        f"&redirect={quote(_sport_redirect(redirect), safe='')}"
        if sport_flow else ""
    )
    try:
        validate_password_strength(password)
    except ValueError:
        return RedirectResponse(
            url=f"{reset_path}?token={quote(token)}&error=weak_password{redirect_suffix}",
            status_code=302,
        )

    user_id = await password_reset.consume_token(token)
    if user_id is None:
        return RedirectResponse(
            url=f"{reset_path}?error=bad_token{redirect_suffix}",
            status_code=302,
        )

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        return RedirectResponse(
            url=f"{reset_path}?error=bad_token{redirect_suffix}",
            status_code=302,
        )

    user.hashed_password = get_password_hash(password)
    await db.commit()

    # Смена пароля снимает блокировку перебора и уведомляет владельца
    await reset_login_failures(user.phone)
    await password_reset.notify_changed(user)

    return RedirectResponse(
        url=f"{login_path}?reset=1{redirect_suffix}",
        status_code=302,
    )
