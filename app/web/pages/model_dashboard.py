# app/web/pages/model_dashboard.py
"""Личный кабинет модели: стат-карточки + 3 саб-таба (Приглашения / Кастинги /
История) + сайдбар с профилем и чек-листом заполненности. Списки подтягиваются
JS-ом с /api/v1/model-matching/* — сама страница отдаёт каркас + счётчики."""
from app.web.components.escaping import e
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import ModelPhoto

from app.services.model_matching_service import get_history_for_model, get_invitations_for_model
from app.web.components.header import render_header
from app.web.components.footer import render_footer
from app.web.components.styles import get_base_styles
from app.web.components.icons import (
    ICON_ALERT_TRIANGLE,
    ICON_BELL,
    ICON_CALENDAR_DAYS,
    ICON_CHECK,
    ICON_CLOCK,
    ICON_HEART_FILLED,
    ICON_SEARCH,
    ICON_X,
)


def _profile_checklist(user) -> str:
    items = [
        ("Добавить фото профиля", bool(getattr(user, "model_photo_url", None)), ""),
        ("Заполнить «О себе»", bool(getattr(user, "model_bio", None)), ""),
        ("Указать, что ищете", bool(getattr(user, "model_looking_for", None)), ""),
        ("Указать город", bool(getattr(user, "city", None)), "/model/join#model-city"),
    ]
    rows = "".join(f"""
        <li style="display:flex;align-items:center;gap:0.6rem;font-size:0.85rem;padding:0.3rem 0">
            <span style="display:flex;height:1.25rem;width:1.25rem;align-items:center;justify-content:center;border-radius:50%;font-size:0.65rem;font-weight:700;flex-shrink:0;{'background:var(--color-success-light);color:var(--color-success)' if done else 'background:var(--color-surface-alt);color:var(--color-muted)'}">{ICON_CHECK if done else '·'}</span>
            <span style="{'color:var(--color-muted);text-decoration:line-through' if done else ''}">{f'<a href="{href}" class="r-btn r-btn--secondary r-btn--sm">{label}</a>' if href and not done else label}</span>
        </li>""" for label, done, href in items)
    return f'<ul style="list-style:none;padding:0;margin:0">{rows}</ul>'


async def render_model_dashboard(db: AsyncSession, user) -> str:
    is_model = bool(getattr(user, "is_model", False))

    if not is_model:
        body = """
        <div class="card" style="padding:2rem;text-align:center">
            <h2 style="margin-bottom:0.75rem">Анкета не заполнена</h2>
            <p class="text-muted" style="margin-bottom:1.5rem">Заведите анкету, чтобы увидеть мастеров, которые ищут моделей для отработки техники.</p>
            <a href="/model/join" class="btn-primary">Стать моделью</a>
        </div>
        """
        return _render_page(user, body)

    moderation = getattr(user, "model_moderation_status", None)
    moderation_value = moderation.value if moderation else "pending"
    approved = moderation_value == "approved"

    status_banner = ""
    if moderation_value == "pending":
        status_banner = f'<div class="profile-alert" style="background:var(--color-warning-light);color:var(--color-warning);border:1px solid var(--color-warning-border);padding:0.75rem 1rem;border-radius:var(--radius-8);margin-bottom:1.5rem">{ICON_CLOCK} Анкета на модерации — лента и лайки станут доступны после одобрения.</div>'
    elif moderation_value == "rejected":
        reason = getattr(user, "model_rejection_reason", "") or ""
        status_banner = (
            '<div class="profile-alert" style="background:var(--color-danger-light);color:var(--color-danger);border:1px solid var(--color-danger-border);padding:0.75rem 1rem;border-radius:var(--radius-8);margin-bottom:1.5rem">'
            f'{ICON_ALERT_TRIANGLE} Анкета отклонена' + (f' — {reason}' if reason else '') +
            '. Обновите анкету в <a href="/model/join">редактировании</a> и она снова уйдёт на проверку.</div>'
        )

    invitations_count = len(await get_invitations_for_model(db, user.id)) if approved else 0
    history = await get_history_for_model(db, user.id)
    visits_count = len(history)
    photos = (await db.scalars(
        select(ModelPhoto.url).where(ModelPhoto.model_user_id == user.id).order_by(ModelPhoto.id)
    )).all()
    gallery = "".join(
        f'<img src="{e(url)}" alt="Фото галереи {index}" loading="lazy">'
        for index, url in enumerate(photos, start=1)
    )
    gallery_body = (
        f'<div class="model-cabinet-gallery">{gallery}</div>' if gallery
        else '<p class="text-muted" style="font-size:0.85rem">Пока нет фото.</p>'
    )

    stat_cards = f"""
    <div class="models-stat-grid">
        <div class="card" style="padding:1.1rem">
            <p class="text-display" style="font-size:1.6rem;margin:0">{invitations_count}</p>
            <p class="text-muted" style="font-size:0.8rem;margin-top:0.25rem">Приглашений</p>
        </div>
        <div class="card" style="padding:1.1rem">
            <p class="text-display" style="font-size:1.6rem;margin:0">{visits_count}</p>
            <p class="text-muted" style="font-size:0.8rem;margin-top:0.25rem">Визитов</p>
        </div>
    </div>
    """

    deck_tab_html = f"""
    <div id="models-subtab-casting" class="models-dash-panel" style="display:none">
        {"" if approved else '<p class="text-muted" style="padding:2rem;text-align:center">Доступно после модерации анкеты</p>'}
        {'''
        <div class="models-card-stack" id="modelDeckStack">
            <p class="text-muted" style="text-align:center;padding:2rem 0">Загрузка…</p>
        </div>
        <div class="models-swipe-buttons">
            <button type="button" class="models-swipe-btn models-swipe-btn-pass" onclick="window.modelDeckButtonSwipe(false)">{ICON_X}</button>
            <button type="button" class="models-swipe-btn models-swipe-btn-like" onclick="window.modelDeckButtonSwipe(true)">{ICON_HEART_FILLED}</button>
        </div>
        ''' if approved else ''}
    </div>
    """

    body = f"""
    <p id="modelSaveStatus" class="profile-alert" role="status" hidden></p>
    <script>
    (() => {{
        const url = new URL(window.location.href);
        const saved = url.searchParams.get('saved');
        if (saved !== 'photo' && saved !== 'profile') return;
        url.searchParams.delete('saved');
        window.history.replaceState(null, '', url.pathname + url.search + url.hash);
        const status = document.getElementById('modelSaveStatus');
        status.textContent = saved === 'photo' ? 'Анкета сохранена. Фото сохранено.' : 'Анкета сохранена.';
        status.hidden = false;
    }})();
    </script>
    {status_banner}
    {stat_cards}
    <div class="models-dash-grid">
        <div>
            <div class="models-subtab-nav">
                <button type="button" class="models-subtab-btn active" data-subtab="invitations" onclick="window.modelDashShowSubtab('invitations')">{ICON_BELL} Приглашения<span class="models-subtab-badge" id="modelInvitationsBadge"></span></button>
                <button type="button" class="models-subtab-btn" data-subtab="casting" onclick="window.modelDashShowSubtab('casting')">{ICON_SEARCH} Кастинги</button>
                <button type="button" class="models-subtab-btn" data-subtab="history" onclick="window.modelDashShowSubtab('history')">{ICON_CALENDAR_DAYS} История</button>
            </div>

            <div id="models-subtab-invitations" class="models-dash-panel">
                {'' if approved else '<p class="text-muted" style="padding:2rem;text-align:center">Доступно после модерации анкеты</p>'}
                <div id="modelInvitationsList"></div>
            </div>

            {deck_tab_html}

            <div id="models-subtab-history" class="models-dash-panel" style="display:none">
                <div id="modelHistoryList"></div>
            </div>
        </div>

        <div>
            <div class="card" style="padding:1.25rem;margin-bottom:1rem">
                <div style="display:flex;align-items:center;gap:0.75rem">
                    {f'<img src="{e(user.model_photo_url)}" alt="" loading="lazy" style="width:56px;height:56px;border-radius:50%;object-fit:cover">' if getattr(user, "model_photo_url", None) else '<div style="width:56px;height:56px;border-radius:50%;background:var(--color-surface-alt);display:flex;align-items:center;justify-content:center;color:var(--color-muted)">?</div>'}
                    <div>
                        <strong>{e(user.full_name or "Ваше имя")}</strong>
                        {f'<p class="text-muted" style="margin:0.25rem 0 0">{e(user.city)}</p>' if getattr(user, "city", None) else ""}
                    </div>
                </div>
                <a href="/model/join" class="btn-outline" style="display:block;text-align:center;margin-top:1rem;font-size:0.85rem">Редактировать профиль</a>
            </div>
            <section class="card" style="padding:1.25rem;margin-bottom:1rem" aria-labelledby="model-cabinet-gallery-title">
                <h3 id="model-cabinet-gallery-title" style="margin-bottom:0.75rem;font-size:0.95rem">Галерея</h3>
                {gallery_body}
                <a href="/model/join#model-gallery" class="r-btn r-btn--secondary r-btn--sm" style="margin-top:0.6rem">Редактировать галерею</a>
            </section>
            <div class="card" style="padding:1.25rem">
                <h3 style="margin-bottom:0.75rem;font-size:0.95rem">Как получить больше заявок</h3>
                {_profile_checklist(user)}
            </div>
        </div>
    </div>
    """
    return _render_page(user, body, approved=approved)


def _render_page(user, body: str, approved: bool = False) -> str:
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Кабинет модели — руми</title>
    {get_base_styles()}
    <style>
        .invite-card {{
            background: var(--color-surface);
            border: 1px solid var(--color-border);
            border-radius: var(--radius-16);
            padding: 1.25rem;
            margin-bottom: 1rem;
        }}
        .status-badge {{ padding: 0.25rem 0.75rem; border-radius: var(--radius-16); font-size: 0.75rem; font-weight: 600; }}
        .status-matched {{ background: var(--color-warning-light); color: var(--color-warning); }}
        .status-booked {{ background: var(--color-success-light); color: var(--color-success); }}
        .status-declined {{ background: var(--color-danger-light); color: var(--color-danger); }}
        .model-cabinet-gallery {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:0.5rem }}
        .model-cabinet-gallery img {{ display:block; width:100%; aspect-ratio:1; object-fit:cover; border-radius:var(--radius-8) }}
        .models-stat-grid {{ display:grid; grid-template-columns:repeat(2,1fr); gap:1rem; max-width:24rem; margin-bottom:1.5rem }}
        .models-dash-grid {{ display:grid; grid-template-columns:1fr; gap:1.5rem }}
        @media (min-width: 1024px) {{ .models-dash-grid {{ grid-template-columns:1fr 300px }} }}
        .models-subtab-nav {{ display:flex; gap:0.25rem; background:var(--color-surface-alt); border-radius:var(--radius-16); padding:0.25rem; margin-bottom:1.25rem; flex-wrap:wrap }}
        .models-subtab-btn {{ flex:1; min-width:8rem; padding:0.6rem; border:none; background:transparent; border-radius:var(--radius-8); cursor:pointer; font-size:0.85rem; font-weight:500; color:var(--color-muted); position:relative }}
        .models-subtab-btn.active {{ background:var(--color-surface); color:var(--color-heading); box-shadow:0 1px 2px rgba(0,0,0,0.06) }}
        .models-subtab-badge {{ display:inline-block; min-width:1.1rem; margin-left:0.3rem; padding:0 0.3rem; border-radius:var(--radius-16); background:var(--color-primary); color:var(--color-on-dark); font-size:0.65rem; font-weight:700 }}
        .models-card-stack {{ position:relative; width:100%; max-width:340px; margin:0 auto 1rem; aspect-ratio:3/4 }}
        .models-swipe-card {{ position:absolute; inset:0; border:1px solid var(--color-border); border-radius:var(--radius-16); overflow:hidden; background:var(--color-surface); box-shadow:0 10px 25px rgba(0,0,0,0.12) }}
        .models-swipe-card-photo {{ position:relative; height:65%; background-size:cover; background-position:center; background-color:var(--color-surface-alt) }}
        .models-swipe-card-photo::after {{ content:''; position:absolute; inset:0; background:linear-gradient(to top, rgba(0,0,0,0.6), transparent 60%) }}
        .models-swipe-card-name {{ position:absolute; left:1rem; right:1rem; bottom:0.75rem; color:var(--color-on-dark) }}
        .models-swipe-card-body {{ padding:0.9rem 1rem; height:35%; overflow:hidden }}
        .models-swipe-buttons {{ display:flex; justify-content:center; gap:1.25rem; margin-top:1rem }}
        .models-swipe-btn {{ width:3.25rem; height:3.25rem; border-radius:50%; border:2px solid var(--color-border); background:var(--color-surface); cursor:pointer; font-size:1.3rem; display:flex; align-items:center; justify-content:center }}
        .models-swipe-btn-like {{ width:3.75rem; height:3.75rem; color:var(--color-success); border-color:var(--color-success-border) }}
        .models-swipe-btn-pass {{ color:var(--color-danger); border-color:var(--color-danger-border) }}

        .model-dash-main {{ padding-top: 5.5rem; }}
        @media (max-width: 1023px) {{
            .model-dash-main {{ padding-top: 4.5rem; }}
            .models-stat-grid {{ max-width: none; }}
        }}
    </style>
</head>
<body class="model-dash-page">
    {render_header("model", user)}

    <main class="model-dash-main">
        <div class="section-container">
            <h1 class="text-display" style="font-size:2rem;margin-bottom:1.5rem">Кабинет модели</h1>
            {body}
        </div>
        {render_footer(user)}
    </main>
</body>
</html>"""
