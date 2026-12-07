"""Общие элементы страницы салона и внешнего профиля."""

from app.web.components import ui
from app.web.components.escaping import e


def profile_identity(name, image, kind_and_city, *, byline="", trailing=""):
    who = f'<p class="salon-who">{e(byline)}</p>' if byline else ""
    return f"""
        <div class="salon-head__top">
            {ui.mark(name, image=image, alt=name, size="xl")}
            <div class="salon-head__id">
                <h1 class="r-display salon-title">{e(name)}</h1>
                {who}
                <p class="salon-where">{e(kind_and_city)}</p>
            </div>
            {trailing}
        </div>"""


def profile_about(title, description):
    if not description:
        return ""
    return f"""
        <section class="salon-block">
            <h2 class="r-subtitle">{e(title)}</h2>
            <p class="r-text salon-about">{e(description)}</p>
        </section>"""


def profile_photo_tile(url, alt, group, *, linked=False):
    lightbox = f'data-lightbox-src="{e(url)}" data-lightbox-alt="{e(alt)}" data-lightbox-group="{e(group)}"'
    image = f'<img src="{e(url)}" alt="{e(alt)}" loading="lazy" decoding="async"'
    if linked:
        return f'<a class="external-profile__shot" href="{e(url)}" {lightbox}>{image}></a>'
    return f'{image} {lightbox}>'


def profile_gallery(title, shots):
    if not shots:
        return ""
    return f"""
        <section class="salon-block">
            <h2 class="r-subtitle">{e(title)}</h2>
            <div class="salon-photos">{shots}</div>
        </section>"""
