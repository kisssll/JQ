"""Публичное представление внешней карточки и его защищённый предпросмотр."""

from app.services.external_catalog_gallery import is_vk_target, public_image_url
from app.web.components import ui
from app.web.components.escaping import e
from app.web.components.footer import render_footer
from app.web.components.header import render_header
from app.web.components.icons import ICON_ARROW_LEFT
from app.web.components.salon_profile import profile_about, profile_gallery, profile_identity, profile_photo_tile
from app.web.components.styles import get_base_styles
from app.web.service_categories import slug_to_label


def photo_section(media_root, entries, title, *, group, numbered=False, legacy_vk_target=None):
    shots = []
    for entry in entries:
        alt = f"Фото работы №{entry.position}"
        local_image = f"{media_root}/gallery/{entry.id}"
        if entry.vk_image_url or entry.vk_target_url:
            image = public_image_url(entry.vk_image_url)
            target = entry.vk_target_url
            if not image or not is_vk_target(target):
                continue
        else:
            image, target = local_image, legacy_vk_target
        if target:
            shot = (
                f'<a class="external-profile__shot" href="{e(target)}" '
                'target="_blank" rel="noopener noreferrer">'
                f'<img src="{e(image)}" alt="{e(alt)} (открыть в VK)" loading="lazy" decoding="async" '
                'referrerpolicy="no-referrer"></a>'
            )
        else:
            shot = profile_photo_tile(local_image, alt, group, linked=True)
        if numbered:
            shot = f'<figure class="external-profile__frame">{shot}<figcaption>№{entry.position}</figcaption></figure>'
        shots.append(shot)
    return profile_gallery(title, "".join(shots))


def external_profile_identity(card, cover=""):
    kind = "Салон" if card.kind == "organization" else "Частный мастер"
    return profile_identity(card.name, cover, f"{kind} · {card.city}", byline=slug_to_label(card.category))


def render_external_profile(card, user, entries, *, has_cover, linked_salon_id=None, preview=False,
                            preview_tools=""):
    public_root = f"/external/{card.id}"
    media_root = f"/external/moderation/{card.id}" if preview else public_root
    organization = card.kind == "organization"
    can_book = linked_salon_id is not None
    cover = f"{media_root}/photo" if has_cover else ""
    identity = external_profile_identity(card, cover)

    def action(label, href, *, kind="primary", source=False):
        data = {"external-source": "1"} if source and not card.synthetic and not preview else None
        return ui.button(label, kind=kind, block=True, href="" if preview else href, disabled=preview, data=data)

    source = action("Открыть источник", public_root + "/source", kind="secondary" if can_book else "primary",
                    source=True)
    primary = action("Записаться", f"/salons/{linked_salon_id}#booking") if can_book else source
    links = []
    if not card.owner_id:
        links.append(("Это мой профиль", public_root + "/claim"))
    if not preview and user and card.owner_id == user.id:
        links.append(("Редактировать профиль", public_root + "/edit"))
    links.append(("Запросить снятие", public_root + "/removal"))
    link_html = "".join(
        f'<span class="r-muted">{e(label)}</span>' if preview else f'<a href="{href}">{e(label)}</a>'
        for label, href in links
    )
    marker = ui.status("Предпросмотр", "neutral") if preview else ""
    status = (f'<div class="salon-marks">{ui.status("Профиль не подтверждён", "neutral")}</div>'
              if not card.owner_id else "")
    header_action = primary if card.status != "removed" else ""
    # Если оператору достался ранее созданный черновик с локальными фото,
    # не скачиваем их повторно и ведём на уже проверенный исходный пост.
    legacy_vk_target = None
    if getattr(card, "lead_finder_review", False) and is_vk_target(card.source_url):
        legacy_vk_target = card.source_url
    approved = photo_section(media_root, [p for p in entries if p.state == "approved"],
                             "Фото работ", group=f"external-{card.id}", numbered=preview,
                             legacy_vk_target=legacy_vk_target)
    candidates = ""
    if preview:
        candidates = photo_section(media_root, [p for p in entries if p.state == "candidate"],
                                   "Фото объявления на проверке", group=f"external-candidates-{card.id}", numbered=True,
                                   legacy_vk_target=legacy_vk_target)
    gallery = f'<div id="gallery">{approved}{candidates}</div>' if approved or candidates else ""
    aside = f"""
        <aside class="salon-aside external-profile__aside">
            <div class="external-profile__primary">{header_action}</div>
            {source if can_book else ""}
            <div class="external-profile__links">{link_html}</div>
        </aside>""" if header_action else ""
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
    <title>{e(card.name)} | руми</title>
    {get_base_styles(analytics=not preview and not card.synthetic)}
</head>
<body class="page-body salon-page external-profile">
    {render_header("salons", user)}
    <div class="main-wrapper">
        <main>
            <div class="section-container">
                <div class="external-profile__nav">
                    <a class="salon-back" href="/salons">{ICON_ARROW_LEFT}Все салоны</a>
                    {marker}
                </div>
                <div class="salon-cols">
                    <div class="salon-main">
                        <header class="salon-head">{identity}{status}</header>
                        {profile_about("О салоне" if organization else "О мастере", card.description)}
                        {gallery}
                        {preview_tools if preview else ""}
                    </div>
                    {aside}
                </div>
            </div>
            {render_footer(user)}
        </main>
    </div>
    {ui.dock(header_action) if header_action else ""}
</body>
</html>"""
