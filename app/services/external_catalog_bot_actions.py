"""Диалог модератора. Изменения и Telegram update фиксируются в одной транзакции."""

from dataclasses import dataclass
import re

from aiogram.types import CopyTextButton, ForceReply, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.models.external_catalog import ExternalBotDesk, ExternalCard, ExternalRequest, ExternalOperatorReview
from app.services import external_catalog as catalog
from app.services import external_catalog_gallery as gallery
from app.services import external_catalog_manual as manual
from app.services import external_catalog_photos as photos
from app.services import external_catalog_operator as op_review
from app.services import external_catalog_operator_notice as op_notice
from app.services import external_catalog_queue_filter as queue_filter
from app.services import external_catalog_telegram as tg
from app.services import external_catalog_training as training
from app.web.service_categories import slug_to_label

PUBLICATION_REASONS = {
    "consent": ("Есть согласие владельца", "Источник проверен. Получено согласие владельца на публикацию."),
    "agreement": ("Есть договорённость с представителем",
                  "Источник проверен. Публикация согласована с представителем, его полномочия проверены."),
}
TICKET_LABELS = {"claim": "Заявка на подтверждение", "removal": "Запрос снятия"}
PROMPTS = {
    "city": "Напишите город из справочника Руми.",
    "category": "Напишите название специализации. Варианты: " + ", ".join(tg.CATEGORY_NAMES) + ".",
    "photo": "Пришлите новое фото салона в ответ на это сообщение.",
    "description": "Напишите краткое описание до 420 знаков своими словами. Контакты и ссылки оставьте за пределами текста.",
    "publish": "Напишите, какое основание для публикации вы проверили.",
    "hide": "Напишите, почему карточку нужно скрыть до проверки.",
    "approved": "Напишите, что вы проверили и почему одобряете обращение.",
    "rejected": "Напишите, что вы проверили и почему отклоняете обращение.",
}


def callback(label, data):
    return InlineKeyboardButton(text=label, callback_data=data)


def mini_button(label, card, actor, purpose, argument="0"):
    return InlineKeyboardButton(text=label, web_app=WebAppInfo(url=tg.mini_url(card, actor.id, purpose, argument)))


def keyboard(*buttons):
    return InlineKeyboardMarkup(inline_keyboard=[[b] for b in buttons])


def start_markup():
    buttons = [callback("Начать", "start"), callback("Продолжить", "continue")]
    if training.seconds_left():
        buttons.append(callback("Учебный режим", "learn:start"))
    return keyboard(*buttons)


@dataclass
class Reply:
    text: str
    markup: InlineKeyboardMarkup | ForceReply
    unauthorized: bool = False
    actor_id: int | None = None
    prompt_nonce: str | None = None
    photo: bytes | None = None
    allow_copy: bool = False


async def digest(db):
    count = await db.scalar(select(func.count()).select_from(catalog.queue_query().order_by(None).subquery()))
    return f"Общая очередь\nКарточек к проверке: {count}.\nОткрыть карточку по номеру: /card номер."


async def desk_card(db, user, *, resume=False, exclude=None):
    stmt = catalog.queue_query()
    if resume:
        desk = await db.get(ExternalBotDesk, user.id)
        if desk:
            card = await db.scalar(stmt.where(ExternalCard.id == desk.card_id))
            if card:
                return card
    if exclude is not None:
        stmt = stmt.where(ExternalCard.id != exclude)
    card = await db.scalar(stmt.limit(1))
    if card:
        await set_desk(db, user, card)
    return card


async def set_desk(db, user, card):
    row = insert(ExternalBotDesk).values(actor_id=user.id, card_id=card.id)
    await db.execute(row.on_conflict_do_update(
        index_elements=[ExternalBotDesk.actor_id], set_={"card_id": row.excluded.card_id},
    ))

def summary(card, notice=""):
    description = tg.CONTACT_DETAILS.sub("", card.description).strip()
    if card.kind == "person":
        words = re.findall(r"[^\W_]+", card.name)
        for word in sorted(set(words), key=len, reverse=True):
            description = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", "…", description, flags=re.IGNORECASE)
    title = f"Черновик №{card.id}" + (f" · {card.name}" if card.kind == "organization" else "")
    header = "\n".join((title, card.city, slug_to_label(card.category)))
    tail = catalog.STATUS_LABELS[card.status] + (f"\n\n{notice}" if notice else "")
    allowance = 1024 - len(f"{header}\n\n{tail}".encode("utf-16-le")) // 2
    encoded = description.encode("utf-16-le")
    if len(encoded) > allowance * 2:
        description = encoded[:max(0, allowance - 1) * 2].decode("utf-16-le", errors="ignore") + "…"
    return "\n".join(filter(None, (header, description, tail)))


def back(card):
    return callback("Назад", f"refresh:{card.id}")


def cancel(pending):
    return callback("Отменить", f"cancel:{pending.nonce}")


async def card_reply(db, user, card, *, notice=""):
    buttons = []
    if card.status != "removed":
        buttons.extend([
            mini_button("Открыть оригинал в VK", card, user, "source"),
            InlineKeyboardButton(text="Предпросмотр на Руми",
                                 url=catalog.absolute_url(f"/external/moderation/{card.id}/preview")),
            callback("Изменить", f"edit:{card.id}:{card.version}"),
        ])
        if card.status in {"draft", "published"}:
            buttons.append(callback("Галерея объявления", f"gallery:{card.id}:{card.version}"))
        for key in await catalog.available_actions(db, card):
            if key != "reopen":
                buttons.append(callback(catalog.TRANSITIONS[key][2], f"do:{card.id}:{card.version}:{key}"))
        tickets = await db.scalars(select(ExternalRequest).where(
            ExternalRequest.card_id == card.id, ExternalRequest.decision.is_(None),
        ).order_by(ExternalRequest.id).limit(10))
        buttons.extend(callback(f"{TICKET_LABELS[t.kind]} №{t.id}", f"ticket:{card.id}:{card.version}:{t.id}")
                       for t in tickets)
    if card.status == "published":
        buttons.append(callback("К очереди", "queue"))
    buttons.append(callback("Продолжить", f"next:{card.id}"))
    return Reply(summary(card, notice), keyboard(*buttons), photo=await photos.profile_photo(db, card))


async def show_input(db, user, card, kind, message_id, ticket_id=None, *, prompt=None):
    pending = await tg.start_input(db, user, card, kind, message_id, ticket_id=ticket_id)
    if kind == "name":
        return Reply(summary(card, "Публичное имя или название в защищённом поле."),
                     keyboard(mini_button("Открыть поле", card, user, "name", pending.nonce), cancel(pending)),
                     photo=await photos.profile_photo(db, card))
    return Reply(summary(card, (prompt or PROMPTS[kind]) + "\nОтветьте на это сообщение. Время на ввод — 5 минут."),
                 keyboard(cancel(pending)), actor_id=user.id, prompt_nonce=pending.nonce)


async def accept_input(db, user, message, pending, load_photo):
    raw = (message.text or "").strip()
    command = raw.partition(" ")[0].split("@")[0]
    if command == "/queue":
        return await queue_reply(db, user)
    if command in {"/start", "/status"}:
        return Reply(await digest(db), start_markup())
    if command == "/card":
        card_id = positive_int(raw.split(maxsplit=1)[1])
        card = await catalog.get_card(db, card_id)
        if card.lead_finder_review and card.status == "draft":
            raise HTTPException(403, "Карточка находится в дневном обзоре")
        if pending:
            await db.delete(pending)
        await set_desk(db, user, card)
        await photos.ensure_vk_photo(db, card)
        return await card_reply(db, user, card)
    if not pending or pending.kind == "name" or (not raw and not message.photo) or raw.startswith("/"):
        return None
    original = message.reply_to_message
    if not original or original.message_id != pending.prompt_message_id:
        if tg.prompt_active(pending):
            return Reply("Ответьте на сообщение с запросом ввода, чтобы применить правку к нужной карточке.",
                         keyboard(cancel(pending)))
        return None
    card = await catalog.get_card(db, pending.card_id, lock=True)
    try:
        if not tg.prompt_active(pending):
            await db.delete(pending)
            return await card_reply(db, user, card, notice="Время ввода истекло. Откройте действие снова.")
        catalog.check_version(card, pending.version)
        if pending.kind == "photo":
            if not message.photo or load_photo is None:
                raise HTTPException(422, "Пришлите изображение как фото")
            await photos.change_photo(db, user, card, await load_photo(message.photo[-1]))
            notice = "Фото заменено."
        elif pending.kind.startswith("gallery:"):
            position = int(pending.kind.partition(":")[2])
            await gallery.decide_photo(db, user, card, position, approve=True, basis=tg.short_basis(raw))
            notice = "Фото допущено в галерею опубликованной карточки."
        elif pending.kind in tg.FIELDS:
            tg.edit_field(db, user, card, pending.kind, raw)
            notice = "Поле сохранено."
        elif pending.kind in {"publish", "hide"}:
            await catalog.moderate(db, user, card.id, pending.version, pending.kind,
                                   basis=tg.short_basis(raw), channel="telegram", commit=False)
            notice = "Решение сохранено."
        elif pending.kind in {"approved", "rejected"}:
            await catalog.resolve_request(db, user, card, pending.ticket_id, pending.kind, tg.short_basis(raw),
                                          channel="telegram", commit=False)
            notice = "Решение по обращению сохранено."
        else:
            raise HTTPException(409, "Поле больше недоступно")
    except HTTPException as error:
        if error.status_code == 422:
            return Reply(f"{error.detail}. Ответьте на исходный запрос ещё раз.", keyboard(cancel(pending)))
        if error.status_code != 409:
            raise
        await db.delete(pending)
        return await card_reply(db, user, card, notice="Данные изменились. Проверьте текущий статус.")
    await db.delete(pending)
    return await card_reply(db, user, card, notice=notice)


def positive_int(value):
    number = int(value)
    if not 0 < number < 2**31:
        raise ValueError
    return number


async def open_ticket(db, card, ticket_id):
    ticket = await db.get(ExternalRequest, ticket_id)
    if not ticket or ticket.card_id != card.id or ticket.decision is not None:
        raise HTTPException(409, "Обращение уже закрыто")
    return ticket


async def handle_callback(db, user, query, pending):
    parts = (query.data or "").split(":")
    command = parts[0]
    if command == "cancel":
        if not pending or pending.nonce != parts[1]:
            if pending:
                card = await catalog.get_card(db, pending.card_id)
                return await card_reply(db, user, card, notice="Эта кнопка относится к другому вводу.")
            return Reply("Ввод уже завершён.", start_markup())
        card = await catalog.get_card(db, pending.card_id)
        await db.delete(pending)
        return await card_reply(db, user, card, notice="Ввод отменён.")
    if command == "queue":
        return Reply(await digest(db), start_markup())
    if command in {"start", "continue", "next"}:
        if pending:
            await db.delete(pending)
        exclude = positive_int(parts[1]) if command == "next" else None
        card = await desk_card(db, user, resume=command == "continue", exclude=exclude)
        if card:
            await photos.ensure_vk_photo(db, card)
            return await card_reply(db, user, card)
        return Reply("В очереди пока нет следующей карточки.", start_markup())

    card = await catalog.get_card(db, positive_int(parts[1]), lock=command not in {"refresh", "gallery"})
    if card.lead_finder_review and card.status == "draft":
        raise HTTPException(403, "Карточка находится в дневном обзоре")
    if command == "refresh":
        await photos.ensure_vk_photo(db, card)
        return await card_reply(db, user, card)
    version = positive_int(parts[2])
    try:
        desk = await db.get(ExternalBotDesk, user.id)
        if not desk or desk.card_id != card.id:
            raise HTTPException(409, "Открыта другая карточка")
        catalog.check_version(card, version)
        if command in {"edit", "field"}:
            if card.status == "removed":
                raise HTTPException(409, "Правка недоступна")
            if command == "edit":
                buttons = [callback(label, f"field:{card.id}:{version}:{key}") for key, label in tg.FIELDS.items()]
                image = await photos.profile_photo(db, card)
                if card.kind == "organization":
                    buttons.append(callback("Заменить фото" if image else "Добавить фото",
                                            f"field:{card.id}:{version}:photo"))
                    if image:
                        buttons.append(callback("Убрать фото", f"unphoto:{card.id}:{version}"))
                return Reply(summary(card, "Выберите поле."), keyboard(*buttons, back(card)), photo=image)
            field = parts[3]
            if field in tg.FIELDS or (field == "photo" and card.kind == "organization"):
                return await show_input(db, user, card, field, query.message.message_id)
        if command == "unphoto":
            if not await photos.selected_photo(db, card):
                raise HTTPException(409, "У карточки нет фото")
            await photos.change_photo(db, user, card, None)
            if pending and pending.card_id == card.id:
                await db.delete(pending)
            return await card_reply(db, user, card, notice="Фото снято.")
        if command == "gallery":
            if card.status not in {"draft", "published"}:
                raise HTTPException(409, "Галерея недоступна для изменения")
            await gallery.ensure_vk_gallery(db, card)
            return await gallery_reply(db, user, card)
        if command in {"gallery_add", "gallery_remove"}:
            position = positive_int(parts[3])
            entries = await gallery.gallery_entries(db, card)
            selected = next((entry for entry in entries if entry.position == position), None)
            if selected is None or card.status not in {"draft", "published"}:
                raise HTTPException(409, "Фото больше недоступно")
            if command == "gallery_add":
                if selected.state != "candidate":
                    raise HTTPException(409, "Фото уже допущено")
                prompt = (f"Откройте объявление и фото №{position} в предпросмотре. "
                          "Укажите проверенное основание для размещения именно этого фото.")
                return await show_input(db, user, card, f"gallery:{position}", query.message.message_id,
                                        prompt=prompt)
            await gallery.decide_photo(db, user, card, position, approve=False, basis="Модератор снял фото")
            if pending and pending.card_id == card.id:
                await db.delete(pending)
            return await gallery_reply(db, user, card, notice="Фото снято.")
        if command in {"ticket", "answer"}:
            ticket = await open_ticket(db, card, positive_int(parts[3]))
            if command == "ticket":
                return Reply(summary(card, f"{TICKET_LABELS[ticket.kind]} №{ticket.id}"), keyboard(
                    mini_button("Посмотреть заявку", card, user, "ticket", str(ticket.id)),
                    callback("Одобрить заявку", f"answer:{card.id}:{version}:{ticket.id}:approved"),
                    callback("Отклонить заявку", f"answer:{card.id}:{version}:{ticket.id}:rejected"),
                    back(card),
                ))
            if parts[4] in {"approved", "rejected"}:
                return await show_input(db, user, card, parts[4], query.message.message_id, ticket.id)
        if command == "do":
            action = parts[3]
            if action not in await catalog.available_actions(db, card) or action == "reopen":
                raise HTTPException(409, "Действие недоступно")
            if action == "publish":
                buttons = [callback(label, f"reason:{card.id}:{version}:{key}")
                           for key, (label, _) in PUBLICATION_REASONS.items()]
                return Reply(summary(card, "После просмотра источника выберите проверенное основание."),
                             keyboard(*buttons, callback("Другое", f"reason:{card.id}:{version}:other"), back(card)))
            if action == "hide":
                return await show_input(db, user, card, "hide", query.message.message_id)
            await catalog.moderate(db, user, card.id, version, "skip", basis="Пропущено в общей очереди",
                                   channel="telegram", commit=False)
        elif command == "reason":
            if "publish" not in await catalog.available_actions(db, card):
                raise HTTPException(409, "Публикация недоступна")
            key = parts[3]
            if key == "other":
                return await show_input(db, user, card, "publish", query.message.message_id)
            if key not in PUBLICATION_REASONS:
                raise ValueError
            await catalog.moderate(db, user, card.id, version, "publish", basis=PUBLICATION_REASONS[key][1],
                                   channel="telegram", commit=False)
        else:
            return await card_reply(db, user, card)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return await card_reply(db, user, card, notice="Данные изменились. Проверьте текущий статус.")
    if pending and pending.card_id == card.id:
        await db.delete(pending)
    return await card_reply(db, user, card, notice="Решение сохранено.")


async def gallery_reply(db, user, card, *, notice=""):
    entries = await gallery.gallery_entries(db, card)
    if not entries:
        return Reply(summary(card, notice or "Доступных фото объявления нет."), keyboard(back(card)),
                     photo=await photos.profile_photo(db, card))
    buttons = [
        InlineKeyboardButton(text="Предпросмотр галереи",
                             url=catalog.absolute_url(f"/external/moderation/{card.id}/preview#gallery")),
    ]
    if gallery.PUBLIC_WALL_POST.fullmatch(card.source_url):
        buttons.append(mini_button("Открыть объявление в VK", card, user, "post"))
    for entry in entries:
        number = entry.position
        suffix = f"{card.id}:{card.version}:{number}"
        if entry.state == "candidate":
            buttons.append(callback(f"Допустить фото №{number}", f"gallery_add:{suffix}"))
        buttons.append(callback(f"Снять фото №{number}", f"gallery_remove:{suffix}"))
    message = notice or "В опубликованной карточке видны только отдельно допущенные фотографии."
    return Reply(summary(card, message), keyboard(*buttons, back(card)), photo=await photos.profile_photo(db, card))


MODERATION_GUIDE = (
    "«Начать» открывает общий список с первой карточки, «Продолжить» возвращает к текущей. "
    "Проверьте источник и предпросмотр, внесите нужные правки и выберите основание перед публикацией. "
    "Галерея и обращения доступны из карточки."
)
TRAINING_GUIDE = (
    "В «Учебном режиме» откройте вымышленный источник и предпросмотр карточки. "
    "Измените город, проверьте учебное фото в галерее и при желании допустите его. "
    "Выберите основание, опубликуйте карточку и откройте результат. "
    "Вернитесь в личную очередь, чтобы открыть другую карточку. Свои публикации можно "
    "посмотреть или снять позже. Учебные карточки видите только вы."
)


def training_button(label, sender, session, screen):
    return InlineKeyboardButton(text=label, web_app=WebAppInfo(url=training.mini_url(sender, session, screen)))


def training_card(sender, session, action=None):
    back_button = callback("К карточке", session.action("card"))
    queue_button = callback("К очереди", session.action("queue"))
    headline = f"Учебная карточка №{session.number} · {session.city}\n{session.name}\n\n"
    if session.status == "removed":
        return Reply(headline + "Карточка снята.", keyboard(
            queue_button, callback("Начать заново", session.action("again")),
        ))
    if session.status == "published":
        return Reply(headline + f"Опубликовано в учебном режиме.\nОснование: {session.basis}", keyboard(
            training_button("Открыть результат", sender, session, "result"),
            queue_button, callback("Снять учебную карточку", session.action("remove")),
        ))
    if action == "edit":
        return Reply(headline + "Выберите город для вымышленной студии.", keyboard(
            *(callback(city, session.action(key)) for key, city in training.CITIES.items()), back_button,
        ))
    if action == "gallery":
        label = "Снять учебное фото" if session.gallery else "Допустить учебное фото"
        status = "Фото допущено." if session.gallery else "Фото ждёт проверки."
        return Reply(headline + status, keyboard(
            training_button("Открыть учебную галерею", sender, session, "gallery"),
            callback(label, session.action("photo")), back_button,
        ))
    if action == "publish":
        return Reply(headline + "Выберите основание для учебной публикации.", keyboard(
            *(callback(label, session.action(key)) for key, label in training.REASONS.items()), back_button,
        ))
    return Reply(headline + "Черновик", keyboard(
        training_button("Открыть учебный источник", sender, session, "source"),
        training_button("Предпросмотр учебного профиля", sender, session, "preview"),
        callback("Изменить город", session.action("edit")),
        callback("Галерея объявления", session.action("gallery")),
        callback("Опубликовать в учебном режиме", session.action("publish")),
        queue_button,
    ))


async def training_queue(sender, *, moderator):
    status_labels = {"draft": "Черновик", "published": "Опубликовано", "removed": "Снята"}
    buttons = []
    summary = ["Личная учебная очередь"]
    for number in training.CARD_NAMES:
        session = await training.get(sender, number)
        if session is None:
            session = training.Session.new(number)
            await training.save(sender, session)
        status = status_labels[session.status]
        summary.append(f"№{number} · {session.name} · {status}")
        buttons.append(callback(f"№{number} · {status}", session.action("card")))
    if moderator:
        buttons.append(callback("К общей очереди", "queue"))
    return Reply("\n".join(summary), keyboard(*buttons))


async def training_callback(db, sender, data):
    if not training.seconds_left():
        return Reply(training.CLOSED, keyboard(), unauthorized=True)
    if data == "learn:start":
        session = await training.get(sender)
        if session is None:
            session = training.Session.new()
            await training.save(sender, session)
        return training_card(sender, session)
    parts = data.split(":")
    if len(parts) != 4:
        return Reply(training.STALE, keyboard(), unauthorized=True)
    _, action, nonce, revision = parts
    session = await training.by_nonce(sender, nonce)
    if not session or revision != str(session.revision):
        return Reply(training.STALE, keyboard(), unauthorized=True)
    if action == "queue":
        moderator = await catalog.telegram_moderator(db, sender, sender)
        return await training_queue(sender, moderator=moderator is not None)
    if action == "card":
        return training_card(sender, session)
    if session.status == "draft":
        if action in {"edit", "gallery", "publish"}:
            return training_card(sender, session, action)
        if action in training.CITIES:
            session.city = training.CITIES[action]
        elif action == "photo":
            session.gallery = not session.gallery
        elif action in training.REASONS:
            session.status = "published"
            session.basis = training.REASONS[action]
        else:
            return Reply(training.STALE, keyboard(), unauthorized=True)
    elif session.status == "published" and action == "remove":
        session.status = "removed"
    elif session.status == "removed" and action == "again":
        session = training.Session.new(session.number)
    else:
        return Reply(training.STALE, keyboard(), unauthorized=True)
    session.revision += 1
    await training.save(sender, session)
    return training_card(sender, session, "gallery" if action == "photo" else None)


def daily_menu():
    return keyboard(callback("Начать дневной обзор / Продолжить", "daily"),
                    callback("Посмотреть очередь", "daily_queue"),
                    callback("Фильтр очереди", "daily_filter"),
                    callback("Мои пачки", "daily_batches"),
                    callback("Добавить карточку", "manual"))


FILTER_PROMPTS = {
    "/city": "Ответьте на это сообщение названием города, например Томск.",
    "/public": "Ответьте на это сообщение ссылкой на паблик ВК или на пост из него.",
}


def daily_filter_reply():
    return Reply("Фильтр готовой очереди. Сначала бот покажет список, не меняя вашу пачку.",
                 keyboard(callback("По городу", "daily_filter_city"),
                          callback("По паблику ВК", "daily_filter_public"),
                          callback("Назад", "refresh")))


async def apply_daily_filter(db, user, command, argument):
    if not argument:
        return daily_filter_reply()
    kind = "city" if command == "/city" else "public"
    try:
        key = queue_filter.city_key(argument) if kind == "city" else await queue_filter.public_id(argument)
    except HTTPException as error:
        return Reply(str(error.detail), daily_menu())
    return await queue_reply(db, user, kind, key)


def queue_card_label(card):
    fields = [f"№{card.id}", card.city, slug_to_label(card.category)]
    if card.kind == "organization":
        fields.append(card.name)
    return " · ".join(" ".join(str(value).split())[:65] for value in fields if value)


async def queue_reply(db, user, kind="all", key=None, *, anchor=0, version=0, page=0):
    criterion = None if kind == "all" else queue_filter.criterion(kind, key)
    count, cards, page = await op_review.queue_preview(db, user, criterion, page)
    current = await op_review.current(db, user)
    expected = current[0].batch if current else 0
    if kind == "city" and cards and not anchor:
        anchor, version = cards[0].id, cards[0].version
    elif kind == "public":
        anchor = key
    scope = f": {key}" if kind == "city" else ""
    lines = [f"Готовая очередь{scope}", f"Свободных анкет: {count}."]
    buttons = []
    if cards:
        lines.append(f"Показаны {page * 10 + 1}–{page * 10 + len(cards)} из первых {min(count, 50)}.")
        lines.extend(queue_card_label(card) for card in cards)
        stamp = f"{kind}:{anchor}:{version}"
        if not current or current[0].state != "notify":
            label = "Отложить текущую и взять эту пачку" if current else "Взять эту пачку"
            buttons.append(callback(label, f"qt:{stamp}:{expected}"))
        else:
            lines.append("Перед переключением завершите уведомление по опубликованной анкете.")
        if page:
            buttons.append(callback("← Предыдущие", f"qp:{stamp}:{page - 1}"))
        if (page + 1) * 10 < min(count, 50):
            buttons.append(callback("Следующие →", f"qp:{stamp}:{page + 1}"))
    else:
        lines.append("Из ВК новые объявления здесь не загружаются.")
    if current:
        lines.append(f"Текущая пачка №{expected} не изменена.")
    buttons.extend((callback("Фильтр очереди", "daily_filter"), callback("Мои пачки", "daily_batches"),
                    callback("К текущей карточке", "refresh")))
    return Reply("\n".join(lines), keyboard(*buttons))


async def callback_queue_key(db, kind, anchor, version):
    if kind == "city":
        card = await db.get(ExternalCard, positive_int(anchor))
        if (not card or not catalog.in_pilot(card) or not card.lead_finder_review
                or card.version != positive_int(version)):
            raise HTTPException(409, "Фильтр устарел")
        return queue_filter.city_key(card.city)
    if kind == "public" and anchor.isascii() and anchor.isdecimal() and 0 < int(anchor) < 9_000_000_000_000_000_000:
        return int(anchor)
    if kind == "all" and anchor == version == "0":
        return None
    raise HTTPException(422, "Фильтр недоступен")


async def batch_list(db, user, page=0):
    current = await op_review.current(db, user)
    expected = current[0].batch if current else 0
    batches = list((await op_review.unfinished_batches(db, user)).items())
    buttons, lines = [], ["Мои незавершённые пачки"]
    if not batches:
        lines.append("Нет незавершённых пачек.")
    for batch, (review, card, remaining) in batches[page * 8:(page + 1) * 8]:
        label = "текущая" if batch == expected else "отложена"
        lines.append(f"№{batch} · {label} · осталось {remaining} · {queue_card_label(card)}")
        if batch != expected and (not current or current[0].state != "notify"):
            buttons.append(callback(f"Вернуться к пачке №{batch}", f"qb:{batch}:{expected}"))
    if page:
        buttons.append(callback("← Предыдущие пачки", f"daily_batches:{page - 1}"))
    if (page + 1) * 8 < len(batches):
        buttons.append(callback("Следующие пачки →", f"daily_batches:{page + 1}"))
    buttons.extend((callback("Посмотреть очередь", "daily_queue"), callback("К текущей карточке", "refresh")))
    return Reply("\n".join(lines), keyboard(*buttons))


async def daily_card(db, user, pair=None, *, notice=""):
    pair = pair or await op_review.current(db, user)
    if not pair:
        return Reply(notice or "Нет открытой пачки. Можно взять следующие 50 кандидатов.", daily_menu())
    review, card = pair
    stamp = f"{card.id}:{card.version}"
    batch_size = await db.scalar(select(func.count()).select_from(ExternalOperatorReview).where(
        ExternalOperatorReview.actor_id == review.actor_id, ExternalOperatorReview.batch == review.batch,
    ))
    position = f"Пачка №{review.batch} · карточка {review.position}/{batch_size}"
    if review.state == "notify":
        draft = op_notice.notice_text(card)
        buttons = []
        if target := op_notice.contact_url(card):
            buttons.append(InlineKeyboardButton(text="Кому написать в VK", url=target))
        buttons.append(InlineKeyboardButton(text="Снимок опубликованной анкеты", url=op_notice.screenshot_url(card)))
        if len(draft) <= 256:
            buttons.append(InlineKeyboardButton(text="Скопировать текст", copy_text=CopyTextButton(text=draft)))
        buttons.append(callback("Написал", f"daily_written:{stamp}"))
        buttons.append(callback("Не удалось уведомить · снять профиль", f"daily_retract:{stamp}"))
        buttons.append(callback("Добавить карточку", "manual"))
        status = "Опубликовано. Уведомление отправьте вручную."
        return Reply(summary(card, f"{position}\n{status}\n{notice}\n\n{draft}"),
                     keyboard(*buttons), allow_copy=True)
    buttons = [
        mini_button("Профиль / сообщество в VK", card, user, "source"),
        InlineKeyboardButton(text="Предпросмотр на Руми",
                             url=catalog.absolute_url(f"/external/moderation/{card.id}/preview")),
        callback("Фото объявления", f"daily_photos:{stamp}"),
        callback("Изменить", f"daily_edit:{stamp}"),
        callback("Опубликовать", f"daily_publish:{stamp}"),
        callback("Забраковать", f"daily_skip:{stamp}"),
        callback("Посмотреть очередь", "daily_queue"),
        callback("Фильтр очереди", "daily_filter"),
        callback("Мои пачки", "daily_batches"),
        callback("Добавить карточку", "manual"),
    ]
    if not card.synthetic and card.source_url.startswith("https://vk.com/wall"):
        buttons.insert(1, InlineKeyboardButton(text="Последний найденный пост в VK", url=card.source_url))
    return Reply(summary(card, f"{position}\n{notice}"), keyboard(*buttons))


async def daily_input(db, user, message, pending, *, bot_id=None):
    raw = (message.text or "").strip()
    parts = raw.split(maxsplit=1)
    command = parts[0].lower().split("@", 1)[0] if parts else ""
    if command in {"/city", "/public"}:
        return await apply_daily_filter(db, user, command, parts[1] if len(parts) == 2 else "")
    if command in {"/start", "/status"}:
        return await daily_card(db, user)
    original = message.reply_to_message
    author = original.from_user if original else None
    if bot_id is not None and author and author.is_bot and author.id == bot_id:
        for filter_command, prompt in FILTER_PROMPTS.items():
            if original.text == prompt:
                return await apply_daily_filter(db, user, filter_command, raw)
    if not pending or pending.kind == "name" or not raw or raw.startswith("/"):
        return None
    original = message.reply_to_message
    if not original or original.message_id != pending.prompt_message_id:
        return Reply("Ответьте на исходный запрос ввода.", daily_menu())
    state = "notify" if pending.kind == "daily_retract" else "review"
    pair = await op_review.assigned(db, user, pending.card_id, state=state, lock=True)
    _, card = pair
    try:
        if not tg.prompt_active(pending):
            raise HTTPException(409, "Время ввода истекло")
        catalog.check_version(card, pending.version)
        if pending.kind in tg.FIELDS:
            tg.edit_field(db, user, card, pending.kind, raw)
        elif pending.kind.startswith("gallery:"):
            position = positive_int(pending.kind.partition(":")[2])
            await gallery.decide_photo(db, user, card, position, approve=True, basis=tg.short_basis(raw))
        elif pending.kind == "daily_publish":
            await op_review.transition(db, user, card.id, pending.version, "publish",
                                       tg.short_basis(raw), notice_possible=True)
        elif pending.kind in {"daily_skip", "daily_retract"}:
            action = "skip" if pending.kind == "daily_skip" else "retract"
            await op_review.transition(db, user, card.id, pending.version, action, tg.short_basis(raw))
        else:
            raise HTTPException(409, "Ввод недоступен")
    except HTTPException as error:
        if error.status_code == 422:
            return Reply(f"{error.detail}. Ответьте на исходный запрос ещё раз.", keyboard(cancel(pending)))
        await db.delete(pending)
        return await daily_card(db, user, notice=str(error.detail))
    await db.delete(pending)
    return await daily_card(db, user, notice="Сохранено.")


async def daily_callback(db, user, query, pending):
    command, *args = (query.data or "").split(":")
    if command == "manual" and not args:
        buttons = [InlineKeyboardButton(text=label, web_app=WebAppInfo(
            url=tg.manual_url(kind, user.id, query.from_user.id),
        )) for kind, label in manual.TYPES.items()]
        return Reply("Выберите тип карточки", keyboard(*buttons, callback("Назад", "refresh")))
    if command == "daily_queue" and not args:
        return await queue_reply(db, user)
    if command == "daily_batches" and len(args) <= 1:
        return await batch_list(db, user, max(0, int(args[0])) if args else 0)
    if command in {"qp", "qt"} and len(args) == 4:
        kind, anchor, version, position = args
        key = await callback_queue_key(db, kind, anchor, version)
        if command == "qp":
            return await queue_reply(db, user, kind, key, anchor=int(anchor), version=int(version),
                                     page=max(0, int(position)))
        criterion = None if kind == "all" else queue_filter.criterion(kind, key)
        pair, error = await op_review.switch_batch(db, user, int(position), criterion=criterion)
        if pair and pending:
            await db.delete(pending)
        return await daily_card(db, user, pair, notice=error or "Открыта новая пачка из очереди.")
    if command == "qb" and len(args) == 2:
        pair, error = await op_review.switch_batch(db, user, int(args[1]), batch=positive_int(args[0]))
        if pair and pending:
            await db.delete(pending)
        return await daily_card(db, user, pair, notice=error or "Пачка продолжена с сохранённой позиции.")
    if command == "daily_filter":
        return daily_filter_reply()
    if command in {"daily_filter_city", "daily_filter_public"} and not args:
        key = "/city" if command.endswith("_city") else "/public"
        placeholder = "Название города" if key == "/city" else "Ссылка ВКонтакте"
        return Reply(FILTER_PROMPTS[key], ForceReply(force_reply=True, input_field_placeholder=placeholder))
    if command == "daily":
        if pending:
            await db.delete(pending)
        return await daily_card(db, user, await op_review.start_batch(db, user))
    if command == "cancel":
        if pending and args == [pending.nonce]:
            await db.delete(pending)
        return await daily_card(db, user)
    if command == "refresh":
        return await daily_card(db, user)
    if not command.startswith("daily_") or len(args) < 2:
        return await daily_card(db, user)
    card_id, version = map(positive_int, args[:2])
    if command == "daily_written":
        await op_review.transition(db, user, card_id, version, "written")
        return await daily_card(db, user, notice="Уведомление отмечено.")
    state = "notify" if command == "daily_retract" else "review"
    _, card = await op_review.assigned(db, user, card_id, state=state, lock=True)
    catalog.check_version(card, version)
    if command == "daily_retract":
        return await show_input(db, user, card, "daily_retract", query.message.message_id,
                                prompt="Укажите причину. Профиль снимется и вернётся в текущий обзор.")
    stamp = f"{card_id}:{version}"
    back_button = callback("К карточке", f"refresh:{card_id}")
    if command == "daily_edit":
        buttons = [callback(label, f"daily_field:{stamp}:{field}") for field, label in tg.FIELDS.items()]
        return Reply(summary(card, "Выберите поле."), keyboard(*buttons, back_button))
    if command == "daily_field" and len(args) == 3 and args[2] in tg.FIELDS:
        field = args[2]
        prompt = PROMPTS.get(field)
        if field == "category":
            prompt = ("Введите специализацию или выберите её в веб-редакторе. Подойдут название или код услуги.")
        return await show_input(db, user, card, field, query.message.message_id, prompt=prompt)
    if command == "daily_photos":
        await gallery.ensure_vk_gallery(db, card)
        buttons = [InlineKeyboardButton(text="Смотреть фото в предпросмотре Руми",
                   url=catalog.absolute_url(f"/external/moderation/{card.id}/preview#gallery"))]
        for entry in await gallery.gallery_entries(db, card):
            if gallery.is_vk_target(entry.vk_target_url):
                buttons.append(InlineKeyboardButton(text=f"Фото №{entry.position} в VK", url=entry.vk_target_url))
            if entry.state == "candidate" and gallery.is_vk_target(entry.vk_target_url):
                buttons.append(callback(f"Допустить фото №{entry.position}", f"daily_photo:{stamp}:{entry.position}"))
            if gallery.is_vk_target(entry.vk_target_url):
                buttons.append(callback(f"Снять фото №{entry.position}", f"daily_unphoto:{stamp}:{entry.position}"))
        return Reply(summary(card, "Проверьте фото в источнике. В публичной анкете видны только допущенные."),
                     keyboard(*buttons, back_button))
    if command in {"daily_photo", "daily_unphoto"} and len(args) == 3:
        position = positive_int(args[2])
        entries = await gallery.gallery_entries(db, card)
        if not any(e.position == position and gallery.is_vk_target(e.vk_target_url) for e in entries):
            raise HTTPException(409, "Фото из VK недоступно")
        if command == "daily_photo":
            return await show_input(db, user, card, f"gallery:{position}", query.message.message_id,
                                    prompt="Укажите проверенное основание для показа этого фото.")
        await gallery.decide_photo(db, user, card, position, approve=False, basis="Оператор снял фото")
        return await daily_card(db, user, notice="Фото снято.")
    if command == "daily_publish":
        return Reply(summary(card, "Проверьте основание для публикации и возможность уведомить владельца в VK."),
                     keyboard(callback("Могу уведомить · указать основание", f"daily_can_notify:{stamp}"),
                              callback("Не могу уведомить · забраковать", f"daily_skip:{stamp}"), back_button))
    if command == "daily_can_notify":
        return await show_input(db, user, card, "daily_publish", query.message.message_id,
                                prompt="Напишите основание и комментарий к публикации.")
    if command == "daily_skip":
        return await show_input(db, user, card, "daily_skip", query.message.message_id,
                                prompt="Напишите, почему карточка не подходит. Профиль не будет опубликован.")
    return await daily_card(db, user)


async def prepare_reply(db, update, load_photo=None, *, bot_id=None):
    query = update.callback_query
    message = query.message if query else update.message
    sender = query.from_user if query else getattr(message, "from_user", None)
    if not message or not sender:
        return None
    learning = query and (query.data or "").startswith("learn:")
    private = message.chat.type == "private"
    own_chat = private and message.chat.id == sender.id and not sender.is_bot
    if learning:
        if not own_chat:
            return Reply("Откройте личный чат с ботом.", keyboard(), unauthorized=True)
        try:
            return await training_callback(db, sender.id, query.data)
        except (HTTPException, RedisError):
            return Reply("Учебный режим временно недоступен.", keyboard(), unauthorized=True)
    if not private:
        return None
    reviewer = await catalog.telegram_review_operator(db, sender.id, message.chat.id)
    if reviewer:
        pending = await tg.get_input(db, reviewer.id, lock=True)
        try:
            if query:
                return await daily_callback(db, reviewer, query, pending)
            return await daily_input(db, reviewer, message, pending, bot_id=bot_id)
        except (HTTPException, ValueError, IndexError):
            return await daily_card(db, reviewer, notice="Действие больше недоступно. Проверьте текущую карточку.")
    user = await catalog.telegram_moderator(db, sender.id, message.chat.id)
    command = (message.text or "").strip().partition(" ")[0].split("@")[0] if not query else ""
    if own_chat and command == "/start":
        if user:
            guide = f"{await digest(db)}\n\n{MODERATION_GUIDE}"
            if training.seconds_left():
                guide += f"\n\n{TRAINING_GUIDE}"
            return Reply(guide, start_markup())
        if settings.EXTERNAL_CATALOG_ENABLED and settings.EXTERNAL_CATALOG_TRAINING_STAGE:
            if training.seconds_left():
                return Reply(TRAINING_GUIDE, keyboard(callback("Учебный режим", "learn:start")))
            return Reply(f"{training.CLOSED}\n\n{TRAINING_GUIDE}", keyboard())
    if not user:
        return Reply("Доступ закрыт", keyboard(), unauthorized=True) if query else None
    pending = await tg.get_input(db, user.id, lock=True)
    try:
        if query:
            return await handle_callback(db, user, query, pending)
        return await accept_input(db, user, message, pending, load_photo)
    except (ValueError, IndexError, HTTPException):
        return Reply("Карточка недоступна.", start_markup())
