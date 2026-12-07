import html
from urllib.parse import quote

from app.core.config import settings
from app.web.components.styles import get_base_styles
from app.web.pages.legal import BUSINESS_OFFER_VERSION, LEGAL_VERSION


_ERRORS = {
    "consent": "Отметьте все обязательные согласия, чтобы продолжить.",
    "documents": "Документы обновились. Обновите страницу и ознакомьтесь с актуальными редакциями.",
    "password": "Проверьте временный пароль и требования к новому паролю.",
}


def render_first_login_page(user, error: str = "") -> str:
    step = user.admin_onboarding_step
    error_html = (
        f'<p class="r-notice r-notice--danger" role="alert">{_ERRORS.get(error, "")}</p>'
        if error in _ERRORS else ""
    )
    body = ""

    if step == "consent":
        from app.models.models import UserRole

        business_role = user.has_role(UserRole.BUSINESS)
        business_offer = ""
        if business_role:
            business_offer = f"""
                <label class="consent"><input type="checkbox" name="business_offer" value="1" required>
                    Принимаю <a href="/license" target="_blank" rel="noopener">
                    лицензионную оферту для бизнеса</a>, редакция {BUSINESS_OFFER_VERSION}.</label>"""
        business_offer_version_input = (
            f'<input type="hidden" name="business_offer_version" value="{BUSINESS_OFFER_VERSION}">'
            if business_role else ""
        )
        body = f"""
            <h1>Согласия для аккаунта</h1>
            <p>Перед началом работы ознакомьтесь с документами и подтвердите согласие.</p>
            {error_html}
            <form method="post" action="/api/v1/auth/admin-onboarding/consent" data-submit-lock>
                <label class="consent"><input type="checkbox" name="pd_consent" value="1" required>
                    Даю согласие на обработку персональных данных по
                    <a href="/consent" target="_blank" rel="noopener">условиям согласия</a>,
                    редакция {LEGAL_VERSION}.</label>
                <label class="consent"><input type="checkbox" name="terms_accepted" value="1" required>
                    Принимаю <a href="/terms" target="_blank" rel="noopener">
                    пользовательское соглашение</a>, редакция {LEGAL_VERSION}.</label>
                {business_offer}
                <input type="hidden" name="legal_version" value="{LEGAL_VERSION}">
                {business_offer_version_input}
                <button class="primary" type="submit">Продолжить</button>
            </form>"""
    elif step == "password":
        body = f"""
            <h1>Задайте новый пароль</h1>
            <p>Временный пароль больше не будет действовать после сохранения нового.</p>
            {error_html}
            <form method="post" action="/api/v1/auth/admin-onboarding/password" data-submit-lock>
                <label>Временный пароль<input type="password" name="temporary_password"
                    autocomplete="current-password" required></label>
                <label>Новый пароль<input type="password" name="new_password"
                    autocomplete="new-password" minlength="8" required></label>
                <label>Повторите новый пароль<input type="password" name="confirm_password"
                    autocomplete="new-password" minlength="8" required></label>
                <p class="hint">Не менее 8 символов: строчные и заглавные буквы, цифра.</p>
                <button class="primary" type="submit">Сохранить пароль</button>
            </form>"""
    elif step == "messengers":
        links = []
        telegram = settings.TG_BOT_USERNAME.strip().removeprefix("@")
        if telegram:
            links.append(
                f'<a class="secondary" href="https://t.me/{quote(telegram, safe="_")}" '
                'target="_blank" rel="noopener">Подключить Telegram</a>'
            )
        max_username = settings.MAX_BOT_USERNAME.strip().removeprefix("@")
        if max_username:
            links.append(
                f'<a class="secondary" href="https://max.ru/{quote(max_username, safe="_")}" '
                'target="_blank" rel="noopener">Подключить MAX</a>'
            )
        body = f"""
            <h1>Подключите уведомления</h1>
            <p>Привяжите Telegram или MAX, чтобы получать уведомления от Руми.
               Этот шаг можно пропустить и выполнить позже в профиле.</p>
            <div class="actions">{"".join(links)}</div>
            <form method="post" action="/api/v1/auth/admin-onboarding/finish" data-submit-lock>
                <button class="primary" type="submit">Пропустить и продолжить</button>
            </form>"""
    else:
        raise ValueError(f"Unknown admin onboarding step: {step}")

    return f"""<!doctype html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Первый вход — Руми</title>
    {get_base_styles()}
    <style>
        body {{ min-height:100vh; display:grid; place-items:center; padding:1.5rem; }}
        .card {{ width:min(100%, 34rem); padding:2rem; background:var(--color-surface);
                 border:1px solid var(--color-border); border-radius:var(--radius-16); }}
        h1 {{ font-size:1.6rem; margin:0 0 1rem; }}
        p {{ line-height:1.6; }}
        form {{ display:grid; gap:1rem; margin-top:1.5rem; }}
        form label:not(.consent) {{ display:grid; gap:.4rem; }}
        input:not([type=checkbox]) {{ width:100%; padding:.75rem; border:1px solid var(--color-border);
                                      border-radius:var(--radius-8); }}
        .consent {{ display:flex; align-items:flex-start; gap:.65rem; line-height:1.5; }}
        .consent input {{ margin-top:.3rem; }}
        .actions {{ display:flex; flex-wrap:wrap; gap:.75rem; margin:1.5rem 0; }}
        .primary,.secondary {{ display:inline-flex; justify-content:center; padding:.75rem 1rem;
            border-radius:var(--radius-8); text-decoration:none; font:inherit; cursor:pointer; }}
        .primary {{ border:0; background:var(--color-primary); color:var(--color-on-status); }}
        .secondary {{ border:1px solid var(--color-border); color:var(--color-heading); }}
        .hint {{ color:var(--color-muted); font-size:.9rem; margin:0; }}
    </style>
</head>
<body>
    <main class="card">
        <p class="hint">Первичная настройка аккаунта · {html.escape(user.full_name or user.phone)}</p>
        {body}
    </main>
</body>
</html>"""
