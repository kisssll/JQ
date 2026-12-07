# app/web/register.py
import html
import secrets
from collections.abc import Mapping
from urllib.parse import quote
from fastapi import Request
from app.core.config import settings
from app.web.components.styles import get_base_styles
from app.web.components.consent import render_consent_block
from app.services.auth_redirect import safe_sport_redirect, sport_guest_booking


def _alert(msg: str) -> str:
    if not msg:
        return ""
    return (
        '<div class="r-notice r-notice--danger auth-alert" role="alert">'
        f'{msg}</div>'
    )


def _sms_code_block(wizard: bool) -> str:
    """Блок ввода кода из СМС. Рендерится, только когда СМС-канал реально
    доступен (live-провайдер, либо mock вне production для разработки)."""
    verify = '<button type="button" class="btn-primary auth-btn" id="checkCodeBtn">Проверить код</button>' if wizard else ""
    return f"""
            <div class="form-group" id="codeGroup" style="display:none">
                <label for="code">Код подтверждения</label>
                <input type="text" id="code" name="code" placeholder="1234" inputmode="numeric" autocomplete="one-time-code" maxlength="16" aria-describedby="codeHint">
                <p id="codeHint" class="auth-field-hint" role="status"></p>
                {verify}
            </div>"""


def _messenger_verify_block(tg: bool, max_: bool, *, prefer_telegram: bool = False) -> str:
    """Кнопки подтверждения через ботов (блок 18): Telegram и/или MAX.
    Бот просит «Поделиться контактом», страница поллит статус
    (verify-messenger.js — один скрипт на оба канала)."""
    buttons = ""
    if tg:
        buttons += """
                <button type="button" class="btn-primary msgr-verify-btn" style="flex:1"
                    data-channel="Telegram" data-start-url="/api/v1/auth/register/tg-start">Подтвердить в Telegram</button>"""
    if max_:
        max_button = """
                <button type="button" class="btn-primary msgr-verify-btn" style="flex:1"
                    data-channel="MAX" data-start-url="/api/v1/auth/register/max-start">Подтвердить в MAX</button>"""
        buttons += f"<details><summary>Другой способ</summary>{max_button}</details>" if prefer_telegram and tg else max_button
    return f"""
            <div class="form-group" id="msgrVerifyGroup">
                <div style="display:flex;gap:0.5rem;flex-wrap:wrap">{buttons}
                </div>
                <p id="msgrHint" class="auth-field-hint" role="status">В мессенджере номер подтверждается кнопкой «Поделиться контактом».</p>
                <a id="msgrOpenLink" target="_blank" rel="noopener" hidden>Открыть бот</a>
            </div>"""


def render_register_page(
    request: Request, *, values: Mapping[str, str] | None = None, sport_route: bool = False,
) -> str:
    """Страница регистрации."""
    q = request.query_params if values is None else values
    wizard = q.get("form") != "classic"
    phone = html.escape(q.get("phone") or "", quote=True)
    # Адрес возврата после регистрации (страница подключения тарифа и т.п.).
    # Проверка на open redirect — на сервере, здесь только переносим значение.
    sport_route = sport_route or request.url.path == "/sport/register"
    redirect_raw = q.get("redirect", "")
    sport_flow = (
        sport_route
        or redirect_raw == "/sport"
        or redirect_raw.startswith("/sport/")
    )
    redirect_target = safe_sport_redirect(redirect_raw) if sport_flow else redirect_raw
    sparta_registration = sport_flow and redirect_target.startswith("/sport/sparta/")
    name_fields = _name_fields(q, required=sparta_registration)
    body_class = "auth-page sport-directory rumi-sport" if sport_flow else "auth-page"
    page_title = "Регистрация в Руми Спорт" if sport_flow else "Регистрация"
    home_href = "/sport" if sport_flow else "/"
    redirect_field = (
        f'<input type="hidden" name="redirect" value="{html.escape(redirect_target, quote=True)}">'
        if redirect_target else ""
    )
    login_path = "/sport/login" if sport_flow else "/login"
    forgot_path = "/sport/forgot-password" if sport_flow else "/forgot-password"
    redirect_query = f"?redirect={html.escape(quote(redirect_target, safe=''), quote=True)}" if redirect_target else ""
    login_href = login_path + redirect_query
    forgot_href = forgot_path + redirect_query
    errors = {
        "phone_exists": "Пользователь с таким телефоном уже зарегистрирован",
        "weak_password": "Придумайте другой пароль. Нужно от 8 символов, большая и маленькая буквы и цифра.",
        "bad_phone": "Неверный формат телефона. Пример: +7 (999) 123-45-67",
        "no_code": "Подтвердите телефон перед регистрацией",
        "no_consent": "Отметьте согласие на обработку персональных данных",
        "bad_code": "Подтверждение не прошло или истекло — попробуйте ещё раз",
        "otp_unavailable": "Сервис подтверждения временно недоступен, попробуйте позже",
        "yandex_no_phone": "Яндекс не поделился вашим номером — зарегистрируйтесь по телефону, это пара минут",
        "vk_no_phone": "VK не поделился вашим номером — зарегистрируйтесь по телефону, это пара минут",
        "bad_full_name": (
            "Укажите фамилию, имя и отчество или отметьте «Нет отчества». Всего до 100 символов."
            if sparta_registration else "Суммарная длина фамилии, имени и отчества — до 100 символов."
        ),
        "sparta_vk_signup": "Для создания аккаунта «Спарты» укажите ФИО и подтвердите номер телефона.",
    }
    error_code = q.get("error", "")
    if error_code == "phone_exists":
        # Чаще всего это не «номер занял кто-то чужой», а повторная отправка
        # своей же формы: первый запрос успел создать аккаунт, второй увидел
        # номер занятым (инцидент 04.09.2026). Поэтому не тупик, а выходы.
        link = 'color:var(--color-danger);font-weight:600;text-decoration:underline'
        banner = _alert(
            "Пользователь с таким телефоном уже зарегистрирован. "
            f'<a href="{login_href}" style="{link}">Войти</a> · '
            f'<a href="{forgot_href}" style="{link}">Забыли пароль?</a>'
            '<div style="margin-top:0.375rem;font-size:0.8125rem">Если вы только что '
            'заполняли эту форму — аккаунт уже создан, войдите с тем паролем, '
            'который придумали.</div>'
        )
    else:
        banner = _alert(errors.get(error_code, ""))

    otp_enabled = settings.OTP_ENABLED
    # Каналы подтверждения. СМС в production с mock-провайдером — не канал
    # (эндпоинт send-code такое отбивает), поэтому и кнопку не рисуем.
    sms_available = otp_enabled and (
        settings.SMS_MODE == "live" or settings.ENVIRONMENT != "production"
    )
    tg_available = otp_enabled and settings.TG_VERIFY_ENABLED and bool(settings.TG_BOT_USERNAME and settings.TG_BOT_TOKEN)
    max_available = otp_enabled and settings.MAX_VERIFY_ENABLED and bool(settings.MAX_BOT_USERNAME and settings.MAX_BOT_TOKEN)

    # Кнопка «Получить код» рядом с телефоном — только при доступном СМС-канале
    phone_input = f'<input type="tel" id="phone" name="phone" value="{phone}" placeholder="+7 (999) 123-45-67" class="phone-input" autocomplete="tel" minlength="11" required>'
    if sms_available:
        phone_group = f"""
            <div class="form-group">
                <label for="phone">Телефон</label>
                {phone_input}
                <button type="button" id="sendCodeBtn" data-start-url="/api/v1/auth/register/send-code" class="btn-primary auth-code-btn">Получить код</button>
            </div>"""
    else:
        phone_group = f"""
            <div class="form-group">
                <label for="phone">Телефон</label>
                {phone_input}
            </div>"""

    # request_id общий для всех каналов (его заполняет otp-code.js либо
    # verify-messenger.js), поэтому hidden-поле рендерится при любом OTP
    verify_blocks = ""
    if otp_enabled:
        verify_blocks = (
            '<input type="hidden" id="request_id" name="request_id" value="">'
            '<p id="verifyRequired" class="auth-field-hint" role="alert" tabindex="-1" hidden>'
            'Сначала подтвердите номер телефона.</p>'
        )
        if tg_available or max_available:
            verify_blocks = _messenger_verify_block(tg_available, max_available, prefer_telegram=sparta_registration) + verify_blocks
        if sms_available:
            verify_blocks = _sms_code_block(wizard) + verify_blocks

    account_fields = f"""
        <div class="form-group">
            <label for="pw">Придумайте пароль</label>
            <input type="password" id="pw" name="password" required minlength="8"
                   autocomplete="new-password" aria-describedby="passwordHint">
            <p id="passwordHint" class="auth-field-hint">От 8 символов, с большой и маленькой буквами и цифрой.</p>
        </div>
        {('<div class="form-group"><label for="password_confirmation">Подтвердите пароль</label>'
          '<input type="password" id="password_confirmation" name="password_confirmation" '
          'required autocomplete="new-password"></div>') if wizard else ""}
        {render_consent_block(action="Регистрируясь")}
    """
    submit = '<button type="submit" id="submitBtn" class="btn-primary auth-btn">Создать аккаунт</button>'
    if wizard:
        fields = _registration_panels(name_fields, phone_group + verify_blocks, account_fields, submit, otp_enabled, bool(sms_available or tg_available or max_available))
        form_attributes = f'data-registration-flow="{secrets.token_urlsafe(24)}" novalidate'
        classic_href = f"{'/sport/register' if sport_flow else '/register'}{redirect_query}"
        classic_href += ("&amp;" if redirect_query else "?") + "form=classic"
        fallback = f'<noscript><p>Для пошаговой регистрации включите JavaScript. <a href="{classic_href}">Открыть обычную форму</a>.</p></noscript>'
    else:
        fields = f'<input type="hidden" name="classic" value="1">{phone_group}{verify_blocks}{name_fields}{account_fields}{submit}'
        form_attributes = "data-submit-lock"
        fallback = ""
    guest = sport_guest_booking(redirect_target) if sport_flow else ""
    guest_link = (
        f'<a class="auth-btn-outline" href="{html.escape(guest, quote=True)}">Записаться на пробное без аккаунта</a>'
        if guest else ""
    )

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{page_title} — Руми</title>
    {get_base_styles()}
</head>
<body class="{body_class}">
    <div class="auth-card">
        <div class="auth-logo">руми.</div>
        {'<p class="auth-context">Руми Спорт</p>' if sport_flow else ''}
        <h1 class="auth-title">Регистрация</h1>
        {banner}
        {fallback}
        <form action="/api/v1/auth/register-web" method="post" {form_attributes}>
            {redirect_field}
            {'<input type="hidden" name="auth_variant" value="sport">' if sport_flow else ''}
            {fields}
        </form>
        <p id="registerRecovery" class="auth-links" hidden>
            <a href="{login_href}">Войти</a> · <a href="{forgot_href}">Забыли пароль?</a>
        </p>
        {guest_link}
        <div class="auth-links">
            Уже есть аккаунт? <a href="{login_href}">Войти</a> · <a href="{home_href}">На главную</a>
        </div>
    </div>
</body>
</html>"""


def _name_fields(values: Mapping[str, str], *, required: bool) -> str:
    fields = (
        ("last_name", "Фамилия", "family-name"),
        ("first_name", "Имя", "given-name"),
        ("patronymic", "Отчество", "additional-name"),
    )
    legacy_parts = values.get("full_name", "").split(maxsplit=2)
    markup = ['<input type="hidden" name="structured_name" value="true">']
    if not required:
        markup.append('<p class="auth-field-hint">Поля ФИО необязательны.</p>')
    for index, (field, label, autocomplete) in enumerate(fields):
        fallback = legacy_parts[index] if index < len(legacy_parts) else ""
        value = html.escape(values.get(field, fallback), quote=True)
        constraint = " required" if required and index < 2 else ""
        maxlength = 60 if required else 100
        markup.append(
            f'<div class="form-group"><label for="{field}">{label}</label>'
            f'<input id="{field}" name="{field}" value="{value}" autocomplete="{autocomplete}"'
            f' maxlength="{maxlength}"{constraint}></div>'
        )
    if required:
        checked = " checked" if values.get("no_patronymic") == "1" else ""
        markup.append(
            '<div class="form-group"><label class="registration-no-patronymic"><input type="checkbox" name="no_patronymic" value="true"'
            f'{checked}> Нет отчества</label></div>'
        )
    return "".join(markup)


def _registration_panels(name, phone, account, submit, otp_enabled, has_channel):
    next_phone = (
        '<button type="button" class="btn-primary auth-btn" data-verify-phone>Далее</button>'
        if not otp_enabled else ''
    )
    unavailable = (
        '<p class="auth-field-hint" role="status">Подтверждение телефона временно недоступно.</p>'
        if otp_enabled and not has_channel else ''
    )
    return f"""
        <section class="registration-panel" data-register-step="1" aria-labelledby="register-name">
            <p class="registration-step">Шаг 1 из 3</p>
            <h2 id="register-name" tabindex="-1">ФИО</h2>
            {name}
            <p class="auth-field-hint" role="alert" data-step-error hidden></p>
            <button type="button" class="btn-primary auth-btn" data-register-next>Далее</button>
        </section>
        <section class="registration-panel" data-register-step="2" aria-labelledby="register-phone" hidden>
            <p class="registration-step">Шаг 2 из 3</p>
            <h2 id="register-phone" tabindex="-1">Подтвердите телефон</h2>
            {phone}{next_phone}{unavailable}
            <p class="auth-field-hint" role="status" data-register-status></p>
            <p class="auth-field-hint" role="alert" data-step-error hidden></p>
            <button type="button" class="btn-primary auth-btn" data-resume-verification hidden>Далее</button>
            <button type="button" class="auth-btn-outline" data-cancel-verification hidden>Отменить подтверждение</button>
            <button type="button" class="auth-btn-outline" data-register-back>Назад</button>
        </section>
        <section class="registration-panel" data-register-step="3" aria-labelledby="register-password" hidden>
            <p class="registration-step">Шаг 3 из 3</p>
            <h2 id="register-password" tabindex="-1">Защитите аккаунт</h2>
            {account}
            <p class="auth-field-hint" role="alert" data-step-error hidden></p>
            {submit}
            <button type="button" class="auth-btn-outline" data-register-back>Назад</button>
        </section>
    """
