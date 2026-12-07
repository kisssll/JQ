"""Два шага входа через MAX в общей карточке авторизации."""
import html
from urllib.parse import urlencode

from app.services.auth_redirect import sport_guest_booking
from app.web.components.styles import get_base_styles
from app.web.components.ui import notice


def login_url(path: str, target: str, error: str = "") -> str:
    params = {"redirect": target}
    if error:
        params["error"] = error
    return f"{path}?{urlencode(params)}"


def render_max_login(
    login_path: str, target: str, bot_url: str, *, code: str = "", error: str = "",
) -> str:
    sport = login_path == "/sport/login"
    body_class = "auth-page sport-directory rumi-sport" if sport else "auth-page"
    path = f"{login_path}/max"
    back = html.escape(login_url(login_path, target), quote=True)
    alert = notice(error, tone="danger") if error else ""
    target_field = f'<input type="hidden" name="redirect" value="{html.escape(target, quote=True)}">'
    register_path = "/sport/register" if sport else "/register"
    register_href = html.escape(login_url(register_path, target), quote=True)
    guest = sport_guest_booking(target) if sport else ""
    guest_link = (
        f'<a href="{html.escape(guest, quote=True)}">Записаться на пробное без аккаунта</a>'
        if guest else ""
    )
    alternatives = f"""<div class="auth-links auth-alternatives">
        <a href="{back}">Другие способы входа</a>
        <a href="{register_href}">Создать аккаунт</a>
        {guest_link}
    </div>"""
    if code:
        command = f"/login {html.escape(code, quote=True)}"
        safe_bot_url = html.escape(bot_url, quote=True)
        form = f"""
            <p class="max-login-instructions">Скопируйте команду и отправьте её в личном чате с ботом Руми.
                Затем нажмите в MAX «Поделиться контактом».</p>
            <div class="form-group">
                <label for="max-login-command">Команда для чата</label>
                <input id="max-login-command" type="text" value="{command}" readonly
                       autocomplete="off" spellcheck="false">
                <button type="button" class="auth-btn-outline" id="max-login-copy" hidden>Скопировать команду</button>
                <p id="max-login-copy-status" role="status"></p>
            </div>
            <a class="auth-btn-outline" href="{safe_bot_url}" target="_blank" rel="noopener noreferrer">Открыть бота в MAX</a>
            <p class="max-login-instructions">После подтверждения вернитесь на эту вкладку.
                Нажмите «Продолжить вход» в течение 5 минут.</p>
            <form action="{path}/finish" method="post">
                <input type="hidden" name="code" value="{html.escape(code, quote=True)}">
                {target_field}
                <button type="submit" class="btn-primary auth-btn">Продолжить вход</button>
                <button type="submit" name="cancel" value="1" class="auth-btn-outline">Отменить вход</button>
            </form>
            <script>
                const copy = document.getElementById('max-login-copy');
                const command = document.getElementById('max-login-command');
                const copyStatus = document.getElementById('max-login-copy-status');
                copy.hidden = false;
                copy.addEventListener('click', async () => {{
                    try {{
                        await navigator.clipboard.writeText(command.value);
                        copyStatus.textContent = 'Команда скопирована.';
                    }} catch {{
                        command.focus();
                        command.select();
                        copyStatus.textContent = 'Скопируйте выделенную команду.';
                    }}
                }});
            </script>"""
    else:
        form = f"""
            <p class="max-login-instructions">Вход через MAX доступен с существующим аккаунтом Руми. Укажите его телефон и подтвердите номер в MAX.</p>
            <form action="{path}/start" method="post">
                {target_field}
                <div class="form-group">
                    <label for="max-login-phone">Телефон</label>
                    <input type="tel" id="max-login-phone" name="phone" class="phone-input"
                           value="+7" autocomplete="tel" required>
                </div>
                <button type="submit" class="btn-primary auth-btn">Получить команду для MAX</button>
            </form>"""
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Войти через MAX — Руми</title>
    {get_base_styles()}
</head>
<body class="{body_class}">
    <main class="auth-card auth-card-max">
        <div class="auth-logo">руми.</div>
        {'<p class="auth-context">Руми Спорт</p>' if sport else ''}
        <h1 class="auth-title">Войти через MAX</h1>
        {alert}
        {form}
        {alternatives}
    </main>
</body>
</html>"""
