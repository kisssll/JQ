"""Мини-приложение получает только те данные, которые нужны открытому действию."""

import json
import secrets

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.limiter import limiter
from app.db.session import get_db
from app.services import external_catalog as catalog
from app.services import external_catalog_gallery as gallery
from app.services import external_catalog_manual as manual
from app.services import external_catalog_telegram as tg
from app.services import external_catalog_training as training
from app.services import external_catalog_operator as op_review
from app.services.external_catalog_bot_actions import card_reply, daily_card, open_ticket
from app.services.external_catalog_bot_media import edit_card_message
from app.web.cities import RUSSIAN_CITIES
from app.web.components.salon_profile import profile_about, profile_gallery, profile_identity
from app.web.pages.external_profile import external_profile_identity
from app.web.service_categories import SERVICE_CATEGORY_GROUPS, slug_to_label

router = APIRouter()
PRIVATE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer"}

MINI_HTML = """<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Карточка Руми</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style nonce="__NONCE__">
body { font: 1rem system-ui; margin: 0; color: var(--tg-theme-text-color, CanvasText);
       background: var(--tg-theme-bg-color, Canvas); }
main { max-width: 32rem; margin-inline: auto; padding: 1.25rem; overflow-wrap: anywhere; }
label, input, button { display: block; margin-block: .6rem; }
input, button { box-sizing: border-box; max-width: 100%; padding: .6rem; font: inherit; }
input { width: 100%; }
a { display: block; margin-block: .75rem; color: var(--tg-theme-link-color, LinkText); }
#details { white-space: pre-wrap; }
#profile .salon-head__top { display: flex; align-items: center; gap: .85rem; }
#profile .r-mark { display: grid; place-items: center; min-width: 3rem; height: 3rem;
                  border: 1px solid currentColor; border-radius: 50%; }
#profile .salon-head__id { min-width: 0; }
#profile .salon-head__id h1 { font-size: 1.65rem; margin: 0; }
#profile .salon-head__id p { margin: .25rem 0 0; }
#profile .salon-block, #profile aside { margin-top: 1.25rem; }
#profile .salon-block h2 { font-size: 1.2rem; }
#profile aside { border-top: 1px solid currentColor; padding-top: .75rem; }
.training-frame { margin: 0; }
.training-frame__image {
    aspect-ratio: 4 / 3; max-width: 20rem; border-radius: 8%;
    border: 1px solid currentColor;
    --frame-ink: var(--tg-theme-accent-text-color, LinkText);
    background:
        repeating-radial-gradient(ellipse at 75% 3%, transparent 0 12px, var(--frame-ink) 13px 15px,
                                  transparent 16px 21px),
        linear-gradient(140deg, var(--tg-theme-bg-color, Canvas),
                        var(--tg-theme-secondary-bg-color, ButtonFace));
}
.training-frame figcaption { margin-top: .4rem; }
#manual-form { --radius-8: 8px; }
#manual-form input, #manual-form select, #manual-form textarea, #manual-form button, #close {
    box-sizing: border-box; min-height: 44px; padding: .6rem; font: inherit;
}
#manual-form input, #manual-form select, #manual-form textarea {
    width: 100%; border: 1px solid color-mix(in srgb, currentColor 35%, transparent);
    border-radius: var(--radius-8); color: inherit; background: var(--tg-theme-bg-color, Canvas);
}
#manual-form label { margin-top: 1rem; }
#manual-form textarea { resize: vertical; }
#manual-form :focus-visible { outline: 2px solid var(--tg-theme-link-color, LinkText); outline-offset: 2px; }
#manual-form [role="alert"] { margin-block: .75rem; }
#manual-save {
    width: 100%; margin-top: 1rem; border: 0; border-radius: var(--radius-8); font-weight: 600;
    background: var(--tg-theme-button-color, ButtonFace); color: var(--tg-theme-button-text-color, ButtonText);
}
#manual-save:disabled { opacity: .7; }

[hidden] { display: none; }
</style></head>
<body><main>
<h1 id="title">Карточка Руми</h1>
<p id="status" role="status">Проверяем доступ…</p>
<p id="details" hidden></p>
<div id="links"></div>
<section id="profile" hidden></section>
<form id="name-form" hidden>
<label for="name">Публичное имя или название</label>
<input id="name" required minlength="2" maxlength="120" autocomplete="off">
<button id="save" type="submit">Сохранить</button>
</form>
<form id="manual-form" hidden>
<label for="manual-source">Ссылка ВКонтакте</label>
<input id="manual-source" name="source" type="url" required maxlength="160" autocomplete="off"
       autocapitalize="off" spellcheck="false" aria-describedby="manual-source-hint">
<small id="manual-source-hint"></small>
<label for="manual-name" id="manual-name-label">Публичное имя или название</label>
<input id="manual-name" name="name" required minlength="2" maxlength="120" autocomplete="off">
<label for="manual-city">Город</label>
<input id="manual-city" name="city" list="manual-cities" required maxlength="100" autocomplete="off">
<datalist id="manual-cities"></datalist>
<label for="manual-category">Специализация</label>
<select id="manual-category" name="category" required>
    <option value="">Выберите специализацию</option>
</select>
<label for="manual-description">Краткое описание</label>
<textarea id="manual-description" name="description" rows="4" required minlength="12" maxlength="420"
          aria-describedby="manual-description-hint"></textarea>
<small id="manual-description-hint">От 12 до 420 знаков, без ссылок и контактов.</small>
<p id="manual-error" role="alert" tabindex="-1" hidden></p>
<button id="manual-save" type="submit">Сохранить черновик</button>
</form>
<button id="close" type="button">Закрыть</button>
</main>
<script nonce="__NONCE__">
const webApp = window.Telegram?.WebApp;
const status = document.getElementById('status');
const heading = document.getElementById('title');
const details = document.getElementById('details');
const links = document.getElementById('links');
const profile = document.getElementById('profile');
const form = document.getElementById('name-form');
const nameInput = document.getElementById('name');
const save = document.getElementById('save');
const manualForm = document.getElementById('manual-form');
const manualError = document.getElementById('manual-error');
const manualSave = document.getElementById('manual-save');
const grant = new URLSearchParams(location.search).get('grant');
webApp?.ready();
document.getElementById('close').addEventListener('click', () => webApp?.close());

async function request(extra = {}) {
    const response = await fetch('/external/tg/data', {
        method: 'POST', credentials: 'omit', cache: 'no-store',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({grant, init_data: webApp.initData, ...extra}),
    });
    const data = await response.json();
    if (!response.ok) {
        const error = new Error(typeof data.detail === 'string' ? data.detail : 'Повторите попытку.');
        error.status = response.status;
        throw error;
    }
    return data;
}

function show(data) {
    heading.textContent = data.title;
    status.textContent = '';
    details.textContent = data.details || '';
    details.hidden = !data.details;
    if (data.profile) {
        profile.innerHTML = data.profile;
        profile.hidden = false;
    }
    if (data.name !== undefined) {
        nameInput.value = data.name;
        form.hidden = false;
    }
    links.replaceChildren();
    for (const link of data.links || []) {
        const item = document.createElement('a');
        item.textContent = link.label;
        item.href = link.url;
        item.rel = 'noopener noreferrer';
        item.addEventListener('click', event => {
            if (webApp.openLink) {
                event.preventDefault();
                webApp.openLink(link.url);
            }
        });
        links.append(item);
    }
    if (data.manual) {
        document.getElementById('manual-source-hint').textContent = data.manual.source_hint;
        document.getElementById('manual-name-label').textContent = data.manual.name_label;
        const cityOptions = document.getElementById('manual-cities');
        for (const city of data.manual.cities) cityOptions.append(new Option(city, city));
        const categories = document.getElementById('manual-category');
        for (const [value, label] of data.manual.categories) categories.append(new Option(label, value));
        manualForm.hidden = false;
    }
}

async function start() {
    if (!webApp?.initData || !grant) {
        status.textContent = 'Откройте свежую кнопку из личного чата с ботом.';
        return;
    }
    try {
        show(await request());
    } catch (error) {
        status.textContent = error.message || 'Не удалось открыть карточку.';
    }
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    save.disabled = true;
    try {
        const data = await request({value: nameInput.value});
        form.hidden = true;
        nameInput.value = '';
        status.textContent = data.message;
    } catch (error) {
        status.textContent = error.message || 'Не удалось сохранить имя.';
        if (error.status === 403 || error.status === 409) {
            form.hidden = true;
            nameInput.value = '';
        }
    } finally {
        save.disabled = false;
    }
});
manualForm.addEventListener('submit', async event => {
    event.preventDefault();
    manualSave.disabled = true;
    manualError.hidden = true;
    try {
        const data = await request({manual: Object.fromEntries(new FormData(manualForm))});
        manualForm.reset();
        manualForm.hidden = true;
        show(data);
        heading.tabIndex = -1;
        heading.focus();
    } catch (error) {
        manualError.textContent = error.message || 'Не удалось сохранить черновик.';
        manualError.hidden = false;
        manualError.focus();
    } finally {
        manualSave.disabled = false;
    }
});
start();
</script></body></html>"""


@router.get(tg.MINI_PATH, response_class=HTMLResponse)
async def mini_page():
    catalog.gate()
    nonce = secrets.token_urlsafe(18)
    return HTMLResponse(MINI_HTML.replace("__NONCE__", nonce), headers={
        **PRIVATE,
        "Content-Security-Policy": (
            "default-src 'none'; script-src https://telegram.org 'nonce-" + nonce + "'; "
            "style-src 'nonce-" + nonce + "'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors https://web.telegram.org"
        ),
    })


async def mini_body(request):
    if request.headers.get("content-type", "").partition(";")[0] != "application/json":
        raise HTTPException(415, "Откройте форму из бота")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 12_000:
            raise HTTPException(413, "Слишком длинный запрос")
        body.extend(chunk)
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or set(data) - {"grant", "init_data", "value", "manual"}:
            raise ValueError
        if not all(isinstance(data.get(key), str) for key in ("grant", "init_data")):
            raise ValueError
        if "value" in data and not isinstance(data["value"], str):
            raise ValueError
        if "manual" in data and (not isinstance(data["manual"], dict)
                                 or not all(isinstance(value, str) for value in data["manual"].values())):
            raise ValueError
        return data
    except (ValueError, UnicodeError):
        raise HTTPException(422, "Откройте форму из бота") from None


async def refresh_name_message(db, user, card, sender, message_id):
    """Отредактировать только исходное сообщение в личном чате модератора."""
    if not message_id:
        return False
    if card.lead_finder_review and catalog.is_review_operator(user):
        reply = await daily_card(db, user, notice="Публичное имя сохранено.")
    else:
        reply = await card_reply(db, user, card, notice="Публичное имя сохранено.")
    try:
        async with Bot(settings.EXTERNAL_CATALOG_BOT_TOKEN,
                       session=AiohttpSession(proxy=settings.TG_PROXY_URL or None, timeout=8)) as bot:
            await edit_card_message(bot, reply, sender, message_id)
        return True
    except TelegramAPIError:
        # Изменение уже сохранено. Повторный ввод с прежней формы закрыт.
        return False


TRAINING_FRAME = """<figure class="training-frame">
<div class="training-frame__image" role="img" aria-label="Учебная иллюстрация укладки"></div>
<figcaption>Кадр №1 · вымышленная иллюстрация</figcaption>
</figure>"""


def render_training(session, screen):
    if screen == "source":
        return {"title": "Учебный источник", "details": (
            f"Вымышленное объявление: {session.name}.\n\n"
            "Оказываем услуги стрижки и укладки. К объявлению приложена учебная иллюстрация. "
            "Для упражнения представьте, что согласие на размещение подтверждено. "
            "У объявления нет внешней ссылки."
        )}
    if screen == "gallery":
        state = "Фото допущено." if session.gallery else "Фото ждёт допуска."
        return {"title": "Учебная галерея", "details": state, "profile": TRAINING_FRAME}

    published = screen == "result"
    identity = profile_identity(
        session.name, "", f"Салон · {session.city}", byline=slug_to_label("strizhki"),
    )
    about = profile_about("О салоне", training.DESCRIPTION)
    gallery_title = "Фото работ" if session.gallery else "Фото объявления на проверке"
    shots = profile_gallery(gallery_title, TRAINING_FRAME) if session.gallery or not published else ""
    return {"title": "Учебная публикация" if published else "Учебный предпросмотр",
            "details": "Вымышленная карточка. Доступна только вам.",
            "profile": f"""
                <article class="salon-main">
                    <header class="salon-head">{identity}<p>Профиль не подтверждён</p></header>
                    {about}
                    {shots}
                </article>
                <aside class="salon-aside">
                    <button type="button" disabled>Открыть источник</button>
                </aside>"""}


async def manual_screen(db, user, sender, data):
    manual.require_operator(user)
    if "value" in data:
        raise HTTPException(422, "Откройте форму добавления карточки")
    kind = tg.verify_manual_launch(data["grant"], user.id, sender)
    if "manual" not in data:
        organization = kind == "organization"
        return {
            "title": f"Добавить карточку · {manual.TYPES[kind]}",
            "manual": {
                "source_hint": ("Формат https://vk.com/club123 или https://vk.com/public123"
                                if organization else "Формат https://vk.com/id123"),
                "name_label": "Публичное название" if organization else "Публичное имя",
                "cities": RUSSIAN_CITIES,
                "categories": [(slug, label) for slug, label, _ in SERVICE_CATEGORY_GROUPS
                               if slug in catalog.HAIR_CATEGORIES],
            },
        }
    card, created = await manual.create_draft(db, user, kind, data["manual"])
    section = "О салоне" if card.kind == "organization" else "О мастере"
    return {
        "title": "Черновик сохранён" if created else "Черновик уже есть",
        "card_id": card.id,
        "details": f"№{card.id} · Черновик. Публикация доступна модератору после проверки источника.",
        "profile": (f'<article class="salon-main"><header class="salon-head">{external_profile_identity(card)}</header>'
                    f'{profile_about(section, card.description)}</article>'),
        "links": [{"label": "Предпросмотр на Руми",
                   "url": catalog.absolute_url(f"/external/moderation/{card.id}/preview")}],
    }


@router.post(tg.MINI_PATH + "/data")
@limiter.limit("30/minute")
async def mini_data(request: Request, db=Depends(get_db)):
    catalog.gate()
    data = await mini_body(request)
    sender = tg.telegram_sender(data["init_data"])
    if data["grant"].startswith("manual."):
        reviewer = await catalog.telegram_review_operator(db, sender, sender)
        return JSONResponse(await manual_screen(db, reviewer, sender, data), headers=PRIVATE)
    if "manual" in data:
        raise HTTPException(403, "Откройте форму добавления карточки")
    if data["grant"].startswith("learn."):
        if "value" in data:
            raise HTTPException(403, "Этот экран открыт для просмотра")
        try:
            session, screen = await training.verify_mini(data["grant"], sender)
        except RedisError:
            raise HTTPException(503, "Учебный режим временно недоступен") from None
        return JSONResponse(render_training(session, screen), headers=PRIVATE)
    reviewer = await catalog.telegram_review_operator(db, sender, sender)
    user = reviewer or await catalog.telegram_moderator(db, sender, sender)
    if not reviewer:
        catalog.require_moderator(user)
    purpose, card_id, version, argument = tg.verify_launch(data["grant"], user.id)
    if reviewer:
        if purpose not in {"source", "name"}:
            raise HTTPException(403, "Экран не относится к дневному обзору")
        await op_review.assigned(db, user, card_id, state="review")
    value = data.get("value")
    if value is not None and purpose != "name":
        raise HTTPException(403, "Этот экран открыт для просмотра")
    pending = await tg.get_input(db, user.id, lock=True) if purpose == "name" else None
    card = await catalog.get_card(db, card_id, lock=value is not None)
    if card.lead_finder_review and card.status == "draft" and not reviewer:
        raise HTTPException(403, "Карточка находится в дневном обзоре")
    catalog.check_version(card, version)
    if card.status == "removed":
        raise HTTPException(409, "Карточка снята")
    if purpose == "name":
        if not tg.prompt_active(pending) or (pending.kind, pending.card_id, pending.version, pending.nonce) != (
            "name", card_id, version, argument,
        ):
            raise HTTPException(409, "Форма закрыта. Откройте поле ещё раз из карточки бота.")
        if value is None:
            return JSONResponse({"title": "Публичное имя", "name": card.name}, headers=PRIVATE)
        tg.edit_field(db, user, card, "name", value)
        message_id = pending.card_message_id
        await db.delete(pending)
        await db.commit()
        refreshed = await refresh_name_message(db, user, card, sender, message_id)
        message = "Имя сохранено. Карточка в чате обновлена." if refreshed else "Имя сохранено. Нажмите «Продолжить» в чате."
        return JSONResponse({"message": message}, headers=PRIVATE)
    if purpose == "source":
        if card.synthetic:
            return JSONResponse({"title": "Вымышленное объявление",
                                 "details": f"Тестовый источник №{card.id}\n{card.description}"}, headers=PRIVATE)
        return JSONResponse({"title": "Оригинал в VK", "links": [
            {"label": "Открыть профиль в VK", "url": catalog.profile_url(card)},
        ]}, headers=PRIVATE)
    if purpose == "post":
        if not (gallery.PUBLIC_WALL_POST.fullmatch(card.source_url) and await gallery.gallery_entries(db, card)):
            raise HTTPException(404, "Объявление недоступно")
        return JSONResponse({"title": "Объявление в VK", "links": [
            {"label": "Открыть объявление в VK", "url": card.source_url},
        ]}, headers=PRIVATE)
    if not argument.isdecimal() or not 0 < int(argument) < 2**31:
        raise HTTPException(403)
    ticket = await open_ticket(db, card, int(argument))
    return JSONResponse({
        "title": f"Обращение №{ticket.id}",
        "details": f"Аккаунт Руми №{ticket.user_id or 'удалён'}\n\n{ticket.basis}",
    }, headers=PRIVATE)
