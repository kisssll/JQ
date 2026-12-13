"""Защищённая очередь, редактор владельца и ограниченный импорт Lead Finder."""

import hmac
from html import escape
from time import time
from types import SimpleNamespace
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import distinct, func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.limiter import limiter
from app.db.session import get_db
from app.models.external_catalog import ExternalCard, ExternalEvent, ExternalRequest
from app.models.models import Master, Salon, User
from app.services import external_catalog as catalog
from app.services import external_catalog_gallery as gallery
from app.services import external_catalog_photos as photos
from app.services import external_catalog_operator as op_review
from app.services import external_catalog_operator_notice as op_notice
from app.services import external_catalog_telegram as tg
from app.services.booking_readiness import collect
from app.services.live_accounts import live_master
from app.services.web_session import session_claims
from app.web.auth import get_current_user_from_cookie
from app.web.components import ui
from app.web.components.header import render_header
from app.web.components.styles import get_base_styles
from app.web.pages.external_profile import render_external_profile
from app.web.pages.salons import SalonQuery, _load_page
from app.web.service_categories import SERVICE_CATEGORY_GROUPS, slug_to_label

router = APIRouter()
QUEUE = "/external/moderation"
PRIVATE = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow",
           "Referrer-Policy": "same-origin"}
IMPORT_BATCH = TypeAdapter(list[catalog.Candidate])


def page(title, content, user, status=200, *, analytics=False):
    return HTMLResponse(
        f'<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(title)} — Руми</title>{get_base_styles(analytics=analytics)}</head><body>'
        f'{render_header("salons", user)}<main class="main-content external-page"><div class="section-container external-work">'
        f'<h1 class="r-display">{escape(title)}</h1>{content}</div></main></body></html>',
        status_code=status, headers=PRIVATE,
    )


def redirect(url):
    return RedirectResponse(url, status_code=303, headers=PRIVATE)


def login(path):
    return redirect("/login?" + urlencode({"redirect": path}))


async def signed_in(request, db):
    catalog.gate()
    return await get_current_user_from_cookie(request, db)


async def operator(request, db):
    user = await signed_in(request, db)
    if user:
        catalog.require_moderator(user)
    return user


def card_url(card_id):
    return f"/external/{card_id}"


def mod_url(card_id):
    return f"{QUEUE}/{card_id}"


@router.post("/api/v1/external-catalog/import")
@limiter.limit("30/minute")
async def import_batch(request: Request, db=Depends(get_db)):
    catalog.gate()
    key = request.headers.get("X-External-Import-Key", "")
    if not settings.EXTERNAL_CATALOG_IMPORT_KEY or not hmac.compare_digest(
        key.encode(), settings.EXTERNAL_CATALOG_IMPORT_KEY.encode(),
    ):
        raise HTTPException(403, "Требуется ключ импорта")
    # Ограничиваем поток до разбора и возвращаем ошибки без исходных данных.
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 160_000:
            raise HTTPException(413, "Пакет слишком большой")
    try:
        candidates = IMPORT_BATCH.validate_json(body)
    except ValidationError:
        raise HTTPException(422, "Проверьте поля и формат пакета") from None
    if not 1 <= len(candidates) <= 100 or len({(c.vk_kind, c.vk_id) for c in candidates}) != len(candidates):
        raise HTTPException(422, "Допустимы от 1 до 100 уникальных профилей")
    return await catalog.import_candidates(db, candidates)


@router.get("/external/{card_id:int}")
async def public_profile(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    card = await catalog.get_card(db, card_id)
    rows, _ = await _load_page(db, SalonQuery(include_external=True, external_id=card_id))
    if card.status != "published" or not rows:
        raise HTTPException(404)
    return await profile_response(db, card, user, rows[0], preview=False)


@router.get("/external/{card_id:int}/source")
async def open_source(card_id: int, request: Request, db=Depends(get_db)):
    card = await catalog.get_card(db, card_id)
    if card.synthetic:
        user = await signed_in(request, db)
        if card.status != "published":
            catalog.require_moderator(user)
        body = (f"<p>{escape(card.name)} · {escape(card.city)}</p>"
                f"<p>{escape(card.description)}</p>")
        return page("Вымышленное объявление", body, user)
    if card.status != "published":
        raise HTTPException(404)
    return RedirectResponse(catalog.profile_url(card), status_code=302, headers={**PRIVATE, "Referrer-Policy": "no-referrer"})


def button(text, *, href=None, kind="primary"):
    return ui.button(text, href=href, kind=kind, type_="submit")


def textarea(name, label, value="", *, required=True, max_length=1500, min_length=None):
    needed = " required" if required else ""
    minimum = f' minlength="{min_length}"' if min_length is not None else ""
    return (f'<label class="r-field">{escape(label)}'
            f'<textarea class="r-input" name="{name}" rows="3" maxlength="{max_length}"{minimum}{needed}>'
            f'{escape(value)}</textarea></label>')


def form(path, content, *, version=None):
    revision = "" if version is None else f'<input type="hidden" name="version" value="{version}">'
    return f'<form class="external-form" method="post" action="{path}">{revision}{content}</form>'


def copy_fields(card):
    fields = []
    for key, label, limit, field_type in (
        ("name", "Публичное имя или название", 120, "text"),
        ("city", "Город", 100, "text"),
    ):
        value = escape(str(getattr(card, key)), quote=True)
        fields.append(f'<label class="r-field">{label}<input class="r-input" type="{field_type}" '
                      f'name="{key}" value="{value}" maxlength="{limit}" required></label>')
    options = "".join(
        f'<option value="{slug}" {"selected" if slug == card.category else ""}>{escape(label)}</option>'
        for slug, label, _ in SERVICE_CATEGORY_GROUPS
        if slug in (catalog.REVIEW_CATEGORIES if card.lead_finder_review else catalog.HAIR_CATEGORIES)
    )
    if card.category == "unclassified":
        options = '<option value="" selected disabled>Укажите специализацию</option>' + options
    fields.append(f'<label class="r-field">Специализация<select name="category" class="r-input">{options}</select></label>')
    fields.append(textarea("description", "Краткое описание своими словами", card.description, max_length=420))
    return "".join(fields)


def read_copy(fields, card):
    try:
        data = {key: fields.get(key) for key in catalog.CardCopy.model_fields if key != "announced_on"}
        allowed = catalog.REVIEW_CATEGORIES if card.lead_finder_review else catalog.HAIR_CATEGORIES
        if data.get("category") not in allowed:
            raise HTTPException(422, "Выберите специализацию")
        return catalog.CardCopy.model_validate(data | {"announced_on": card.announced_on})
    except ValidationError:
        raise HTTPException(422, "Проверьте поля профиля") from None


def number(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        raise HTTPException(422, "Ожидается номер") from None


async def fresh_vk_id(request):
    token = request.cookies.get("access_token")
    claims = await session_claims(token) if token else None
    if claims and 0 <= time() - claims.get("iat", 0) <= 600:
        return claims.get("vk_oauth_id")
    return None


async def applicant_page(card_id: int, kind: str, request: Request, db=Depends(get_db)):
    if kind not in {"claim", "removal"}:
        raise HTTPException(404)
    user = await signed_in(request, db)
    card = await catalog.get_card(db, card_id)
    is_owner = user is not None and card.owner_id == user.id
    if kind == "claim" and is_owner and card.status in {"published", "hidden"}:
        return redirect(f"{card_url(card.id)}/edit")
    if card.status != "published" and not (kind == "removal" and card.status == "hidden"):
        raise HTTPException(404)
    path = f"{card_url(card.id)}/{kind}"
    if not user:
        return login(path)
    title = "Подтвердить владение" if kind == "claim" else "Запросить снятие"
    body = f'<p class="r-text">{escape(card.name)}</p>'
    if kind == "removal" and is_owner:
        body += "<p>Карточка исчезнет из каталога сразу после подтверждения.</p>"
        body += form(path, button("Снять карточку", kind="danger"))
    else:
        if kind == "claim" and card.kind == "person" and card.vk_kind == "personal":
            vk_id = await fresh_vk_id(request)
            if vk_id == card.vk_id:
                return page(title, body + form(path, button("Подтвердить профиль ВКонтакте")), user)
            if vk_id:
                body += "<p>VK ID из входа не совпал с идентификатором источника.</p>"
            if settings.VK_OAUTH_ENABLED:
                body += button("Войти через VK ID", href="/api/v1/auth/vk/start?" + urlencode({"redirect": path}))
        label = "Как проверить ваши полномочия" if kind == "claim" else "Почему карточку нужно снять"
        body += "<p>Опишите основание для проверки. Укажите только сведения, нужные модератору.</p>"
        body += form(path, textarea("basis", label) + button("Отправить на проверку", kind="secondary"))
    return page(title, body, user)


@limiter.limit("15/minute")
async def applicant_action(card_id: int, kind: str, request: Request, db=Depends(get_db)):
    if kind not in {"claim", "removal"}:
        raise HTTPException(404)
    user = await signed_in(request, db)
    if not user:
        raise HTTPException(401)
    async with request.form() as fields:
        basis = fields.get("basis", "")
        result = await catalog.request_card(
            db, user, card_id, kind, basis if isinstance(basis, str) else "",
            await fresh_vk_id(request) if kind == "claim" else None,
        )
    if result == "owner":
        return redirect(f"{card_url(card_id)}/edit")
    title = "Карточка снята" if result == "removed" else "Обращение принято"
    hint = "Обращение появилось в очереди модерации." if result == "queued" else ""
    return page(title, f'<p>{hint}</p>' + button("Вернуться в каталог", href="/salons", kind="secondary"), user)


@router.get("/external/{card_id:int}/edit")
async def edit_page(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    if not user:
        return login(f"{card_url(card_id)}/edit")
    card = await owner_card(db, user, card_id)
    path = f"{card_url(card.id)}/edit"
    body = form(path, copy_fields(card) + button("Сохранить профиль"), version=card.version)
    salons = await catalog.owned_salons(db, user.id)
    body += '<section class="r-card external-form"><h2 class="r-h2">Онлайн-запись</h2>'
    body += '<p>Настройте запись в кабинете Руми. Затем свяжите карточку с профилем записи.</p>'
    body += button("Настроить запись в Руми", href="/business/dashboard",
                   kind="secondary") if salons else button("Подключить запись", href="/business", kind="secondary")
    if salons:
        options = '<option value="0">Без связи</option>' + "".join(
            f'<option value="{s.id}" {"selected" if s.id == card.salon_id else ""}>{escape(s.name)}</option>'
            for s in salons
        )
        body += form(
            path + "/booking",
            f'<label class="r-field">Профиль записи<select class="r-input" name="salon_id">{options}</select></label>'
            + button("Сохранить связь", kind="secondary"), version=card.version,
        )
    body += '</section>'
    body += button("Снять карточку", href=f"{card_url(card.id)}/removal", kind="secondary")
    return page("Редактировать профиль", body, user)


async def owner_card(db, user, card_id, *, lock=False):
    card = await catalog.get_card(db, card_id, lock=lock)
    if card.owner_id != user.id or card.status not in {"published", "hidden"}:
        raise HTTPException(404)
    return card


@router.post("/external/{card_id:int}/edit")
@router.post("/external/{card_id:int}/edit/booking")
async def edit_action(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    if not user:
        raise HTTPException(401)
    card = await owner_card(db, user, card_id, lock=True)
    async with request.form() as fields:
        catalog.check_version(card, number(fields.get("version")))
        if request.url.path.endswith("/booking"):
            salon_id = number(fields.get("salon_id"))
            if salon_id:
                salons = {s.id: s for s in await catalog.owned_salons(db, user.id)}
                salon = salons.get(salon_id)
                if not salon:
                    raise HTTPException(403, "Требуется право владельца профиля записи")
                masters = (await db.scalars(select(Master).where(Master.salon_id == salon_id, live_master()))).all()
                readiness = await collect(db, salon, masters, solo=False)
                if not readiness.can_book:
                    raise HTTPException(409, "Сначала завершите настройку онлайн-записи в кабинете Руми")
            if card.salon_id != (salon_id or None):
                card.salon_id = salon_id or None
                catalog.changed(db, card, "link_booking" if salon_id else "unlink_booking",
                                user.id, "Выбор подтверждённого владельца")
        else:
            for field, value in read_copy(fields, card).model_dump().items():
                setattr(card, field, value)
            catalog.changed(db, card, "owner_edit", user.id, "Правка подтверждённого владельца")
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Профиль записи уже связан с другой карточкой") from None
    return redirect(f"{card_url(card_id)}/edit")


@router.get(QUEUE)
async def queue_page(request: Request, after: int = 0, db=Depends(get_db)):
    user = await operator(request, db)
    if not user:
        return login(QUEUE)
    offset = max(0, after)
    cards = (await db.scalars(catalog.queue_query().offset(offset).limit(31))).all()
    body = '<ul class="external-queue">' + "".join(
        f'<li><a href="{mod_url(c.id)}">№{c.id} · {escape(c.name)}</a> '
        f'<span>{escape(c.city)} · {escape(slug_to_label(c.category))} · {catalog.STATUS_LABELS[c.status]}</span></li>'
        for c in cards[:30]
    ) + "</ul>" if cards else "<p>В очереди пока пусто.</p>"
    body += form(QUEUE + "/jump",
                 '<label class="r-field">Номер карточки<input type="number" min="1" name="id" class="r-input" required></label>'
                 + button("Открыть карточку", kind="secondary"))
    if len(cards) > 30:
        body += button("Следующая страница", kind="secondary", href=f"{QUEUE}?after={offset + 30}")
    if settings.EXTERNAL_CATALOG_ALLOW_REAL:
        claims, confirmations, bookings = (await db.execute(
            select(
                func.count(distinct(ExternalEvent.card_id)).filter(
                    ExternalEvent.action.in_(("request_claim", "claim_vk"))),
                func.count(distinct(ExternalEvent.card_id)).filter(
                    ExternalEvent.action.in_(("claim_vk", "claim_approved"))),
                func.count(distinct(ExternalEvent.card_id)).filter(ExternalEvent.action == "link_booking"),
            ).join(ExternalCard, ExternalCard.id == ExternalEvent.card_id).where(~ExternalCard.synthetic),
        )).one()
        body += (f'<p>Карточки с запросом владения: {claims} · Подтверждено: {confirmations} · '
                 f'Подключали запись: {bookings}</p>')
    return page("Очередь внешних карточек", body, user)


@router.post(QUEUE + "/jump")
async def queue_jump(request: Request, db=Depends(get_db)):
    if not await operator(request, db):
        raise HTTPException(401)
    async with request.form() as fields:
        return redirect(mod_url(number(fields.get("id"))))


def photo_response(image):
    if not image:
        raise HTTPException(404)
    return Response(image, media_type="image/jpeg", headers=PRIVATE)


@router.get("/external/{card_id:int}/photo")
async def public_photo(card_id: int, db=Depends(get_db)):
    card = await catalog.get_card(db, card_id)
    if card.status != "published":
        raise HTTPException(404)
    if card.salon_id and await db.scalar(select(Salon.archived_at).where(Salon.id == card.salon_id)):
        raise HTTPException(404)
    return photo_response(await photos.profile_photo(db, card))


@router.get(QUEUE + "/{card_id:int}/photo")
async def moderator_photo(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    card = await catalog.get_card(db, card_id)
    await preview_access(db, user, card)
    return photo_response(await photos.profile_photo(db, card))


@router.get("/external/{card_id:int}/gallery/{photo_id:int}")
async def public_gallery_photo(card_id: int, photo_id: int, db=Depends(get_db)):
    return photo_response(await gallery.gallery_image(db, card_id, photo_id))


@router.get(QUEUE + "/{card_id:int}/gallery/{photo_id:int}")
async def moderator_gallery_photo(card_id: int, photo_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    await preview_access(db, user, await catalog.get_card(db, card_id))
    return photo_response(await gallery.gallery_image(db, card_id, photo_id, moderator=True))


async def preview_access(db, user, card):
    if card.lead_finder_review and card.status == "draft":
        await op_review.assigned(db, user, card.id, state="review")
    elif card.status == "draft" and catalog.is_review_operator(user):
        created = await catalog.manual_creation(db, card.id)
        if not created or created.actor_id != user.id:
            catalog.require_moderator(user)
    else:
        catalog.require_moderator(user)


def preview_editor(card, *, fields=None, error=""):
    path = mod_url(card.id) + "/preview/edit"
    shown = card
    if fields is not None:
        shown = SimpleNamespace(lead_finder_review=card.lead_finder_review, **{
            key: str(fields.get(key, getattr(card, key)))[:limit]
            for key, limit in (("name", 120), ("city", 100), ("category", 40), ("description", 420))
        })
    basis = str(fields.get("basis", ""))[:1500] if fields is not None else ""
    checked = fields is not None and fields.get("source_checked") == "1"
    warning = f'<p role="alert">{escape(error)}</p>' if error else ""
    return ('<section id="preview-edit"><h2 class="r-h2">Правка карточки</h2>'
            + warning
            + form(path, copy_fields(shown) + source_checked(checked=checked)
                   + textarea("basis", "Основание правки (от 3 до 1500 знаков)", basis, min_length=3)
                   + button("Сохранить правку"), version=card.version)
            + "</section>")


async def profile_response(db, card, user, row, *, preview):
    has_cover = bool(card.kind == "person" or (row["has_photo"] if row else await photos.selected_photo(db, card)))
    entries = await gallery.gallery_entries(db, card)
    return HTMLResponse(render_external_profile(
        card, user, entries, has_cover=has_cover and card.status != "removed",
        linked_salon_id=row["linked_salon_id"] if row else None, preview=preview,
        preview_tools=preview_editor(card) if preview and card.lead_finder_review and card.status == "draft" else "",
    ), headers=PRIVATE)


@router.get(QUEUE + "/{card_id:int}/preview")
async def preview_page(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    if not user:
        return login(mod_url(card_id) + "/preview")
    card = await catalog.get_card(db, card_id)
    await preview_access(db, user, card)
    if await photos.ensure_vk_photo(db, card):
        await db.commit()
    if await gallery.ensure_vk_gallery(db, card):
        await db.commit()
    rows, _ = await _load_page(db, SalonQuery(include_external=True, external_id=card_id))
    return await profile_response(db, card, user, rows[0] if rows else None, preview=True)


@router.post(QUEUE + "/{card_id:int}/preview/edit")
async def review_preview_edit(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    _, card = await op_review.assigned(db, user, card_id, state="review", lock=True)
    async with request.form() as fields:
        catalog.check_version(card, number(fields.get("version")))
        try:
            if fields.get("source_checked") != "1":
                raise HTTPException(422, "Подтвердите проверку источника")
            basis = catalog.require_basis(str(fields.get("basis", "")))
            copy = read_copy(fields, card).model_dump()
            for field in ("name", "description"):
                tg.no_contacts(copy[field])
        except HTTPException as error:
            if error.status_code != 422:
                raise
            content = preview_editor(card, fields=fields, error=str(error.detail))
            content += button("Вернуться к предпросмотру", href=mod_url(card.id) + "/preview", kind="secondary")
            return page("Не удалось сохранить правку", content, user, status=422)
        for field, value in copy.items():
            setattr(card, field, value)
        catalog.changed(db, card, "edit", user.id, basis)
    await db.commit()
    return redirect(mod_url(card_id) + "/preview#preview-edit")


@router.get("/external/{card_id:int}/share-image")
async def review_share_image(card_id: int, request: Request, db=Depends(get_db)):
    user = await signed_in(request, db)
    if not user:
        return login(card_url(card_id) + "/share-image")
    _, card = await op_review.assigned(db, user, card_id, state="notify")
    return op_notice.render_notice_capture(card)


@router.get(QUEUE + "/{card_id:int}")
async def review_page(card_id: int, request: Request, db=Depends(get_db)):
    user = await operator(request, db)
    if not user:
        return login(mod_url(card_id))
    card = await catalog.get_card(db, card_id)
    if card.lead_finder_review and card.status == "draft":
        raise HTTPException(403, "Карточка находится в дневном обзоре")
    if await photos.ensure_vk_photo(db, card):
        await db.commit()
    return await review_view(db, user, card)


def source_checked(*, checked=False):
    selected = " checked" if checked else ""
    return (f'<label><input type="checkbox" name="source_checked" value="1" required{selected}> '
            'Я открыл источник и проверил основание</label>')


EVENT_LABELS = {
    "import": "Импорт", catalog.MANUAL_CREATE: "Ручной черновик",
    "review": "Проверка источника", "publish": "Публикация",
    "skip": "Пропуск", "hide": "Скрытие", "reopen": "Возврат в очередь",
    "remove": "Снятие", "close_request": "Закрытие обращения", "claim_vk": "Подтверждение через VK ID",
    "request_claim": "Заявка на подтверждение", "request_removal": "Запрос снятия",
    "claim_approved": "Владелец подтверждён", "claim_rejected": "Заявка отклонена",
    "removal_approved": "Снятие одобрено", "removal_rejected": "Снятие отклонено",
    "link_booking": "Связь с записью", "unlink_booking": "Связь с записью снята",
    "gallery_import": "Фото объявления загружены", "gallery_approve": "Фото допущено",
    "gallery_remove": "Фото галереи снято",
    "photo_auto": "Фото из VK", "photo_replace": "Фото заменено", "photo_remove": "Фото снято",
    "owner_edit": "Правка владельца", "edit": "Правка модератора", "comment": "Комментарий",
    "notified": "Отмечено ручное уведомление", "review_retract": "Возврат на обзор без уведомления",
}


async def review_view(db, user, card, error=None):
    path = mod_url(card.id)
    body = button("К очереди", href=QUEUE, kind="secondary")
    if error:
        body += f'<p role="alert">{escape(str(error.detail))}</p>'
    body += (f'<p>{escape(card.city)} · {escape(slug_to_label(card.category))} · '
             f'{catalog.STATUS_LABELS[card.status]}</p>'
             f'<p>{escape(card.description)}</p>')
    source = f"{card_url(card.id)}/source" if card.synthetic else catalog.profile_url(card)
    body += (f'<p><a href="{escape(source, quote=True)}" target="_blank" rel="noopener noreferrer">'
             'Открыть источник</a></p>')
    body += (f'<p>Подтверждённый владелец Руми №{card.owner_id}</p>' if card.owner_id
             else "<p>Профиль не подтверждён</p>")
    actions = await catalog.available_actions(db, card)
    for action in actions:
        label = catalog.TRANSITIONS[action][2]
        check = source_checked() if action == "publish" else ""
        body += form(
            f"{path}/{action}", f'<fieldset><legend>{label}</legend>{check}'
            + textarea("basis", "Основание решения") + button(label, kind="secondary") + "</fieldset>",
            version=card.version,
        )
    if card.status != "removed":
        body += form(path + "/edit", '<h2 class="r-h2">Правка карточки</h2>' + copy_fields(card) + source_checked()
                     + textarea("basis", "Основание правки") + button("Сохранить правку"), version=card.version)

    tickets = (await db.scalars(select(ExternalRequest).where(
        ExternalRequest.card_id == card.id,
    ).order_by(ExternalRequest.decision.is_not(None), ExternalRequest.id.desc()).limit(100))).all()
    if tickets:
        body += '<h2 class="r-h2">Обращения</h2>'
    for ticket in tickets:
        title = "Подтверждение владения" if ticket.kind == "claim" else "Снятие карточки"
        body += (f'<section class="r-card external-form"><h3>{title} №{ticket.id}</h3>'
                 f'<p>Аккаунт Руми №{ticket.user_id or "удалён"}</p><p>{escape(ticket.basis)}</p>')
        if ticket.decision:
            body += "<p>Решение: " + ("подтверждено" if ticket.decision == "approved" else "отклонено") + "</p>"
        else:
            body += form(path + "/resolve",
                         f'<input type="hidden" name="ticket_id" value="{ticket.id}">'
                         + textarea("basis", "Что проверили и почему приняли решение")
                         + '<div class="external-actions">'
                         '<button class="r-btn r-btn--secondary" name="decision" value="approved">Подтвердить</button>'
                         '<button class="r-btn r-btn--secondary" name="decision" value="rejected">Отклонить</button>'
                         '</div>', version=card.version)
        body += "</section>"
    body += form(path + "/comment", textarea("basis", "Комментарий для общей очереди")
                 + button("Добавить комментарий", kind="secondary"))

    events = (await db.execute(select(ExternalEvent, User.full_name)
              .outerjoin(User, User.id == ExternalEvent.actor_id)
              .where(ExternalEvent.card_id == card.id)
              .order_by(ExternalEvent.id.desc()).limit(100))).all()
    body += '<h2 class="r-h2">История</h2><ol class="external-queue">'
    for event, actor_name in events:
        actor = f"{actor_name or 'Аккаунт Руми'} №{event.actor_id}" if event.actor_id else "Система"
        body += (f'<li><strong>{EVENT_LABELS[event.action]}</strong> · {escape(actor)} · '
                 f'<time datetime="{event.created_at.isoformat()}">{event.created_at:%d.%m.%Y %H:%M %Z}</time>'
                 f'<p>{escape(event.basis)}</p></li>')
    body += "</ol>"
    if card.status in {"published", "removed"}:
        public_url = catalog.absolute_url(card_url(card.id) if card.status == "published" else "/salons")
        latest = next((e.action for e, _ in events if e.action in {"publish", "edit", "owner_edit"}), None)
        template = ("По вашему профилю обновлена информация в каталоге Руми."
                    if latest in {"owner_edit", "edit"} else "Профиль опубликован в каталоге Руми.")
        if card.status == "removed":
            template = "Карточка вашего профиля снята из каталога Руми."
        body += ('<section class="r-card external-form"><h2 class="r-h2">Сервисное уведомление</h2>'
                 '<p>Для ручной отправки при наличии основания и разрешённого канала.</p>'
                 f'<textarea class="r-input" rows="3" readonly>{escape(template + " " + public_url)}</textarea></section>')
    return page(f"Карточка №{card.id} · {card.name}", body, user, error.status_code if error else 200)


@router.post(QUEUE + "/{card_id:int}/{action}")
async def review_action(card_id: int, action: str, request: Request, db=Depends(get_db)):
    user = await operator(request, db)
    if not user:
        raise HTTPException(401)
    try:
        async with request.form() as fields:
            basis = catalog.require_basis(str(fields.get("basis", "")))
            if action in {"publish", "edit"} and fields.get("source_checked") != "1":
                raise HTTPException(422, "Подтвердите проверку источника")
            if action in catalog.TRANSITIONS:
                await catalog.moderate(db, user, card_id, number(fields.get("version")), action, basis=basis)
            else:
                card = await catalog.get_card(db, card_id, lock=True)
                if card.lead_finder_review and card.status == "draft":
                    raise HTTPException(403, "Карточка находится в дневном обзоре")
                if action != "comment":
                    catalog.check_version(card, number(fields.get("version")))
                if action == "comment":
                    catalog.audit(db, card, action, user.id, basis)
                elif action == "edit" and card.status != "removed":
                    for field, value in read_copy(fields, card).model_dump().items():
                        setattr(card, field, value)
                    catalog.changed(db, card, action, user.id, basis)
                elif action == "resolve" and fields.get("decision") in {"approved", "rejected"}:
                    await catalog.resolve_request(db, user, card, number(fields.get("ticket_id")),
                                                  fields["decision"], basis)
                else:
                    raise HTTPException(409, "Действие недоступно")
                await db.commit()
    except HTTPException as error:
        if error.status_code not in {409, 422}:
            raise
        actor_id = user.id
        await db.rollback()
        user = await db.get(User, actor_id)
        return await review_view(db, user, await catalog.get_card(db, card_id), error)
    return redirect(mod_url(card_id))

# Конкретные пути редактора регистрируются до параметра kind.
router.add_api_route("/external/{card_id:int}/{kind}", applicant_page, methods=["GET"])
router.add_api_route("/external/{card_id:int}/{kind}", applicant_action, methods=["POST"])
