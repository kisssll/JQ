"""Диалог модератора. Изменения и Telegram update фиксируются в одной транзакции."""

from dataclasses import dataclass
import re

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.models.external_catalog import ExternalBotDesk, ExternalCard, ExternalRequest
from app.services import external_catalog as catalog
from app.services import external_catalog_photos as photos
from app.services import external_catalog_telegram as tg
from app.services.external_catalog_bot_media import master_avatar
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
    return keyboard(callback("Начать", "start"), callback("Продолжить", "continue"))


@dataclass
class Reply:
    text: str
    markup: InlineKeyboardMarkup
    unauthorized: bool = False
    actor_id: int | None = None
    prompt_nonce: str | None = None
    photo: bytes | None = None


async def digest(db):
    count = await db.scalar(select(func.count()).select_from(catalog.queue_query().order_by(None).subquery()))
    return f"Общая очередь\nКарточек к проверке: {count}."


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
        row = insert(ExternalBotDesk).values(actor_id=user.id, card_id=card.id)
        await db.execute(row.on_conflict_do_update(
            index_elements=[ExternalBotDesk.actor_id], set_={"card_id": row.excluded.card_id},
        ))
    return card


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


async def card_image(db, card):
    photo = await photos.selected_photo(db, card)
    if photo is None and card.kind == "person" and card.status != "removed":
        return master_avatar()
    return photo


async def card_reply(db, user, card, *, notice=""):
    buttons = []
    if card.status != "removed":
        buttons.extend([
            mini_button("Открыть оригинал в VK", card, user, "source"),
            InlineKeyboardButton(text="Предпросмотр на Руми",
                                 url=catalog.absolute_url(f"/external/moderation/{card.id}/preview")),
            callback("Изменить", f"edit:{card.id}:{card.version}"),
        ])
        for key in await catalog.available_actions(db, card):
            if key != "reopen":
                buttons.append(callback(catalog.TRANSITIONS[key][2], f"do:{card.id}:{card.version}:{key}"))
        tickets = await db.scalars(select(ExternalRequest).where(
            ExternalRequest.card_id == card.id, ExternalRequest.decision.is_(None),
        ).order_by(ExternalRequest.id).limit(10))
        buttons.extend(callback(f"{TICKET_LABELS[t.kind]} №{t.id}", f"ticket:{card.id}:{card.version}:{t.id}")
                       for t in tickets)
    buttons.append(callback("Продолжить", f"next:{card.id}"))
    return Reply(summary(card, notice), keyboard(*buttons), photo=await card_image(db, card))


async def show_input(db, user, card, kind, message_id, ticket_id=None):
    pending = await tg.start_input(db, user, card, kind, message_id, ticket_id=ticket_id)
    if kind == "name":
        return Reply(summary(card, "Публичное имя или название в защищённом поле."),
                     keyboard(mini_button("Открыть поле", card, user, "name", pending.nonce), cancel(pending)),
                     photo=await card_image(db, card))
    return Reply(summary(card, PROMPTS[kind] + "\nОтветьте на это сообщение. Время на ввод — 5 минут."),
                 keyboard(cancel(pending)), actor_id=user.id, prompt_nonce=pending.nonce)


async def accept_input(db, user, message, pending, load_photo):
    raw = (message.text or "").strip()
    command = raw.partition(" ")[0].split("@")[0]
    if command in {"/start", "/status"}:
        return Reply(await digest(db), start_markup())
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
    if command in {"start", "continue", "next"}:
        if pending:
            await db.delete(pending)
        exclude = positive_int(parts[1]) if command == "next" else None
        card = await desk_card(db, user, resume=command == "continue", exclude=exclude)
        if card:
            await photos.ensure_vk_photo(db, card)
            return await card_reply(db, user, card)
        return Reply("В очереди пока нет следующей карточки.", start_markup())

    card = await catalog.get_card(db, positive_int(parts[1]), lock=command != "refresh")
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
                image = await card_image(db, card)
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


async def prepare_reply(db, update, load_photo=None):
    query = update.callback_query
    message = query.message if query else update.message
    sender = query.from_user if query else getattr(message, "from_user", None)
    if not message or not sender or message.chat.type != "private":
        return None
    user = await catalog.telegram_moderator(db, sender.id, message.chat.id)
    if not user:
        return Reply("Доступ закрыт", keyboard(), unauthorized=True) if query else None
    pending = await tg.get_input(db, user.id, lock=True)
    try:
        if query:
            return await handle_callback(db, user, query, pending)
        return await accept_input(db, user, message, pending, load_photo)
    except (ValueError, IndexError, HTTPException):
        return Reply("Карточка недоступна.", start_markup())
