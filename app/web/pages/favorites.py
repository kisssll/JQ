# app/web/pages/favorites.py
"""«Избранное» — салоны и мастера, к которым человек хочет вернуться.

Карточка салона здесь ТА ЖЕ, что в каталоге: один сборщик
(``salons.render_card``) на тех же колонках и с теми же дополнениями
(услуги с ценой, акции, ближайшие окна). Прежняя версия рисовала свою
карточку руками — с рейтингом «0.0» у салона без отзывов, без услуг и без
свободного времени, — и человек, перешедший в избранное из каталога, видел
тот же салон в другом виде и беднее.

У мастера карточка своя (``ui.person_card``), но из тех же частей: ни услуг,
ни окон у мастера в избранном нет, и карточка с пятью пустыми ветками
читалась бы хуже двух честных.

Видимость: активный и не скрытый владельцем. Специально МЯГЧЕ каталожной —
салон, у которого кончился тариф, из личного списка исчезать не должен,
иначе человек решит, что сам его удалил. Ровно это условие стояло здесь и
до переделки вида.
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.live_accounts import live_master
from app.models.models import Favorite, Master, Salon, User as UserModel
from app.web.components import ui
from app.web.components.footer import render_footer
from app.web.components.cabinet import plural, render_cabinet
from app.web.components.header import render_header
from app.web.components.icons import ICON_HEART, ICON_HEART_FILLED
from app.web.components.styles import get_base_styles
from app.web.pages.salons import load_cards_by_ids

#: Что сказать по итогам действия. Параметр в адресе ставит эндпоинт
#: ``/api/v1/favorites/toggle-*`` при переходе без JS — до этого захода его
#: никто не читал, и человек без скрипта не понимал, сработало ли нажатие.
_NOTICES = {
    "added": ("Добавлено в избранное.", "success"),
    "removed": ("Убрано из избранного.", "neutral"),
}


def _heart(kind: str, obj_id: int) -> str:
    """Закрашенное сердечко на карточке мастера.

    Разметка один в один с сердечком карточки салона (``ui.salon_card``):
    тот же класс, те же data-атрибуты, тот же обработчик. Отдельная функция
    только потому, что ``person_card`` принимает «правый верхний угол» готовой
    разметкой — своих кнопок у неё нет.
    """
    return (
        f'<button class="favorite-btn r-salon__fav liked" type="button" '
        f'data-type="{kind}" data-id="{obj_id}" '
        f'data-icon-heart="{ICON_HEART.replace(chr(34), "&quot;")}" '
        f'data-icon-heart-filled="{ICON_HEART_FILLED.replace(chr(34), "&quot;")}" '
        f'aria-pressed="true" aria-label="Убрать из избранного" '
        f'title="Убрать из избранного">'
        f'<span class="heart-icon">{ICON_HEART_FILLED}</span></button>'
    )


async def render_favorites_page(db: AsyncSession, user, notice: str = "", sport: bool = False) -> str:
    """Страница избранного (бьюти или спорт)."""
    if sport:
        return await _render_sport_favorites_page(db, user, notice=notice)
    favorites = (await db.execute(
        select(Favorite).where(Favorite.user_id == user.id)
        .order_by(Favorite.created_at.desc())
    )).scalars().all()

    salon_order = [f.salon_id for f in favorites if f.salon_id]
    master_order = [f.master_id for f in favorites if f.master_id]

    # ---------- Салоны ----------
    cards_by_id = await load_cards_by_ids(db, salon_order)
    salon_cards = ""
    n_salons = 0
    for salon_id in salon_order:
        card = cards_by_id.get(salon_id)
        if not card:
            continue
        # Убрать из избранного — ТО ЖЕ сердечко, которым человек карточку
        # добавил: оно уже стоит в карточке каталога и здесь приходит
        # закрашенным. Второй кнопки «Убрать» рядом с ним нет намеренно — это
        # был бы второй орган управления одним и тем же.
        salon_cards += card
        n_salons += 1

    # ---------- Мастера ----------
    master_cards = ""
    n_masters = 0
    if master_order:
        masters = {
            m.id: m for m in (await db.execute(
                select(Master).join(Salon, Salon.id == Master.salon_id)
                .where(Master.id.in_(master_order), live_master(), Salon.archived_at.is_(None))
            )).scalars().all()
        }
        user_ids = {m.user_id for m in masters.values() if m.user_id}
        names = {}
        if user_ids:
            names = {
                u.id: (u.full_name or "") for u in (await db.execute(
                    select(UserModel).where(UserModel.id.in_(user_ids))
                )).scalars().all()
            }
        salon_ids = {m.salon_id for m in masters.values() if m.salon_id}
        salon_names = {}
        if salon_ids:
            salon_names = {
                s.id: (s.name or "") for s in (await db.execute(
                    select(Salon).where(Salon.id.in_(salon_ids), Salon.is_active == True)  # noqa: E712
                )).scalars().all()
            }

        for master_id in master_order:
            master = masters.get(master_id)
            if master is None:
                continue
            n_masters += 1
            master_cards += ui.person_card(
                name=names.get(master.user_id, "") or "Мастер",
                href=f"/masters/{master.id}",
                meta=master.specialization or "",
                where=salon_names.get(master.salon_id, ""),
                rating=master.rating or 0.0,
                avatar_url=getattr(master, "photo_url", "") or "",
                aside=_heart("master", master.id),
                all_label="Услуги и запись",
            )

    notice_html = ""
    if notice in _NOTICES:
        text, tone = _NOTICES[notice]
        notice_html = ui.notice(text, tone=tone)

    # ---------- Пустые состояния ----------
    # Оба объясняют, КАК сюда что-то попадает, и ведут в каталог ссылкой:
    # «пока ничего нет» без выхода — тупик, а избранное пустое у каждого, кто
    # зашёл на него первым.
    if not salon_cards and not master_cards:
        body = ui.empty_state(
            "В избранном пока пусто",
            text="Нажмите сердечко на карточке мастера или салона — и он появится "
                 "здесь, чтобы не искать заново.",
            action_label="Открыть каталог",
            action_href="/salons",
        )
    else:
        groups = []
        if salon_cards:
            groups.append(
                '<section class="fav-group">'
                + ui.section_head("Салоны")
                + f'<div class="fav-list">{salon_cards}</div></section>'
            )
        if master_cards:
            groups.append(
                '<section class="fav-group">'
                + ui.section_head("Мастера")
                + f'<div class="fav-list">{master_cards}</div></section>'
            )
        body = "".join(groups)

    from app.services.cabinet_badge import load_badges
    badges = await load_badges(db, user)
    stats = ([(str(n_salons), plural(n_salons, "салон", "салона", "салонов")),
              (str(n_masters), plural(n_masters, "мастер", "мастера", "мастеров"))]
             if (n_salons or n_masters) else None)

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
    <title>Избранное — руми</title>
    <meta name="robots" content="noindex, nofollow">
    {get_base_styles()}
</head>
<body class="page-body">
    {render_header("favorites", user)}

    <main class="main-content cabinet-main favorites-main">
        {render_cabinet(
            user, "favorites", "Избранное",
            "Мастера и салоны, к которым вы хотите вернуться.",
            notice_html + body,
            action=("Открыть каталог", "/salons"),
            stats=stats,
            badge=badges,
        )}
        {render_footer(user)}
    </main>

    {ui.sheet(
        '<p class="r-text" id="favWhat"></p>'
        '<p class="r-text r-muted">Карточку всегда можно вернуть сердечком.</p>'
        '<div class="sheet-actions">'
        + ui.button("Убрать", kind="danger", block=True, element_id="favConfirm")
        + ui.button("Оставить", kind="secondary", block=True,
                    data={"sheet-close": "1"})
        + '</div>',
        element_id="favSheet", title="Убрать из избранного?")}
</body>
</html>"""


async def _render_sport_favorites_page(db: AsyncSession, user, notice: str = "") -> str:
    from app.services.cabinet_badge import load_badges
    badges = await load_badges(db, user)

    body = ui.empty_state(
        "В избранном пока нет клубов",
        text="Сохраняйте понравившиеся спортивные клубы, чтобы быстро переходить к расписанию тренировок.",
        action_label="Каталог клубов",
        action_href="/sport/clubs",
    )

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
    <title>Избранное — Руми Спорт</title>
    <meta name="robots" content="noindex, nofollow">
    {get_base_styles()}
</head>
<body class="page-body sport-directory">
    {render_header("sport_favorites", user)}

    <main class="main-content cabinet-main favorites-main">
        {render_cabinet(
            user, "favorites", "Избранное",
            "Спортивные клубы и тренеры, к которым вы хотите вернуться.",
            body,
            action=("Каталог клубов", "/sport/clubs"),
            badge=badges,
            sport=True,
        )}
        {render_footer(user, sport=True)}
    </main>
</body>
</html>"""

