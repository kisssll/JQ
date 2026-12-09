"""Материалы для ручного уведомления о публикации внешней карточки."""

from fastapi import HTTPException
from fastapi.responses import HTMLResponse

from app.services import external_catalog as catalog
from app.web.components.styles import _asset_version, get_base_styles

_CAPTURE_JS_V = _asset_version("external-capture.js")


def profile_path(card):
    return f"/external/{int(card.id)}"


def contact_url(card):
    if card.synthetic:
        return None
    return catalog.profile_url(card)


def screenshot_url(card):
    return catalog.absolute_url(profile_path(card) + "/share-image")


def notice_text(card):
    if card.status != "published":
        raise HTTPException(404)
    url = catalog.absolute_url(profile_path(card))
    draft = (
        "Здравствуйте! Мы добавили ваш профиль в витрину «Красота» на Руми, "
        "чтобы вас могли найти клиенты. "
        f"{url}\n\n"
        "Исправить или снять анкету можно по ссылке в профиле."
    )
    if card.synthetic:
        return "Учебный пример. Никому не отправлять.\n\n" + draft
    return draft


def render_notice_capture(card):
    """Страница оператора; права и назначение проверяет вызывающий маршрут."""
    if card.status != "published":
        raise HTTPException(404)
    path = profile_path(card)
    return HTMLResponse(f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Снимок опубликованной анкеты — Руми</title>
  {get_base_styles(analytics=False)}
  <script type="module" src="/static/dist/external-capture.js?v={_CAPTURE_JS_V}"></script>
</head>
<body class="page-body salon-page external-profile">
  <main class="section-container" data-external-capture="{path}">
    <h1 class="r-subtitle">Снимок опубликованной анкеты</h1>
    <p><a href="{path}">Открыть анкету на Руми</a></p>
    <p role="status" data-capture-status>Загружаем опубликованную анкету…</p>
    <div class="salon-main" data-capture-card></div>
    <p><a data-capture-download class="r-btn r-btn--primary" download="rumi-{int(card.id)}.png" hidden>Скачать PNG</a></p>
    <noscript>Для сохранения снимка нужен JavaScript. Можно открыть анкету и сделать снимок вручную.</noscript>
  </main>
</body>
</html>""", headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})
