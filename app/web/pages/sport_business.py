import html
from urllib.parse import quote

from app.models.sport import SportOrganization
from app.web.components.footer import render_footer
from app.web.components.header import render_header
from app.web.components.styles import get_base_styles


SPARTA_WORKSPACE = "/sport/business/clubs/sparta"


def sport_club_admin_path(slug: str) -> str:
    return SPARTA_WORKSPACE if slug == "sparta" else f"/sport/{quote(slug, safe='')}/admin"


def render_sport_business_dashboard_page(
    user,
    organizations: list[tuple[SportOrganization, str]],
) -> str:
    status_labels = {
        "pending": "На модерации",
        "approved": "Опубликован",
        "rejected": "Отклонён",
    }
    role_labels = {
        "owner": "Владелец",
        "admin": "Администратор",
        "manager": "Управляющий",
        "trainer": "Тренер",
    }
    cards = "".join(
        '<article class="sport-business__application sport-business-dashboard__card">'
        '<div class="sport-business-dashboard__card-head">'
        f'<h2>{html.escape(organization.name)}</h2>'
        f'<span class="sport-business-dashboard__status sport-business-dashboard__status--'
        f'{html.escape(organization.moderation_status, quote=True)}">'
        f'{html.escape(status_labels.get(organization.moderation_status, organization.moderation_status))}'
        '</span></div>'
        f'<p class="sport-business-dashboard__meta">{html.escape(organization.city)}'
        f'<span>{html.escape(role_labels.get(role, role))}</span></p>'
        + (
            f'<p class="sport-business-dashboard__rejection">{html.escape(organization.rejection_reason)}</p>'
            if organization.rejection_reason else ""
        )
        + f'<a class="sport-business-dashboard__link" href="{sport_club_admin_path(organization.slug)}">'
        'Открыть панель клуба →</a>'
        + "</article>"
        for organization, role in organizations
    )
    if not cards:
        cards = (
            '<div class="sport-business-dashboard__empty">'
            '<h2>Пока нет подключённых клубов</h2>'
            '<p>Подайте заявку, чтобы создать страницу клуба и управлять расписанием, записями и командой.</p>'
            '<a class="sport-business-dashboard__link" href="/sport/business/register-gym">Подключить клуб →</a>'
            '</div>'
        )
    return f"""<!doctype html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Панель спортивного клуба — Руми</title>
    <meta name="description" content="Управление спортивными клубами в Руми Спорт.">
    <meta name="robots" content="noindex,follow">
    {get_base_styles()}
</head>
<body class="sport-directory rumi-sport">
    {render_header("sport_business", user)}
    <main class="sport-business sport-business-dashboard">
        <div class="sport-business-dashboard__intro">
            <p class="sport-page-eyebrow">Руми Спорт · бизнес-панель</p>
            <h1>Ваши клубы</h1>
            <p class="sport-business__lead">Управляйте страницами организаций, расписанием и командой из одного места.</p>
        </div>
        <section class="sport-business-dashboard__grid" aria-label="Спортивные клубы">
            {cards}
        </section>
        <a class="sport-business-dashboard__add" href="/sport/business/register-gym">Подключить ещё один клуб</a>
    </main>
    {render_footer(user, sport=True)}
</body>
</html>"""

def render_sport_business_demo() -> str:
    """Преддоговорный показ на вымышленных данных без чтения записей клубов."""
    return f"""<!doctype html>
<html lang="ru">
<head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Демо кабинета клуба | Руми Спорт</title>
    {get_base_styles()}
</head>
<body class="sport-directory rumi-sport">
    <main class="sport-business">
        <a href="/sport/business">← Руми Спорт для клубов</a>
        <h1>Демо кабинета клуба</h1>
        <p>Пример расписания и записей на вымышленных данных. Доступен только просмотр.</p>
        <section class="sport-business__application">
            <h2>Расписание на среду</h2>
            <ul>
                <li>10:00–11:00 · Функциональная тренировка · Зал 1 · 8 из 12 мест занято</li>
                <li>18:30–19:30 · Йога для начинающих · Зал 2 · 6 из 10 мест занято</li>
            </ul>
        </section>
        <section class="sport-business__application">
            <h2>Записи на занятия</h2>
            <ul>
                <li>Участник 1 · Функциональная тренировка · Заявка получена</li>
                <li>Участник 2 · Йога для начинающих · Запись подтверждена</li>
            </ul>
        </section>
    </main>
</body>
</html>"""
