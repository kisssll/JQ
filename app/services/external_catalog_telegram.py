"""Авторизация мини-приложения и состояние ввода модератора."""

import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.config import settings
from app.models.external_catalog import ExternalBotInput
from app.services import external_catalog as catalog
from app.web.service_categories import SERVICE_CATEGORY_GROUPS

MINI_PATH = "/external/tg"
INPUT_TTL = timedelta(minutes=5)
LINK_TTL = timedelta(minutes=20)
FIELDS = {
    "name": "Публичное имя / название",
    "city": "Город",
    "category": "Специализация",
    "description": "Краткое описание",
}
CATEGORY_NAMES = {
    label.casefold(): slug
    for slug, label, _ in SERVICE_CATEGORY_GROUPS if slug in catalog.REVIEW_CATEGORIES
}
CONTACT_DETAILS = re.compile(r"https?://|www\.|(?:vk\.com|t\.me)/|[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}|"
                             r"(?<!\d)\+?\d(?:[ ()-]*\d){8,}", re.IGNORECASE)
def utcnow():
    return datetime.now(timezone.utc)


def prompt_active(pending):
    return pending is not None and pending.expires_at > utcnow()


async def get_input(db, actor_id, *, lock=False):
    return await db.get(ExternalBotInput, actor_id, with_for_update=lock, populate_existing=lock)


async def start_input(db, user, card, kind, message_id, *, ticket_id=None):
    row = await get_input(db, user.id, lock=True)
    if row is None:
        row = ExternalBotInput(actor_id=user.id)
        db.add(row)
    row.card_id = card.id
    row.version = card.version
    row.kind = kind
    row.nonce = secrets.token_urlsafe(12)
    row.expires_at = utcnow() + INPUT_TTL
    row.ticket_id = ticket_id
    row.prompt_message_id = None
    row.card_message_id = message_id
    return row


def no_contacts(value):
    if CONTACT_DETAILS.search(value):
        raise HTTPException(422, "Уберите ссылки и контактные данные")
    return value


def short_basis(value):
    basis = no_contacts(value.strip())
    if not 3 <= len(basis) <= 300:
        raise HTTPException(422, "Укажите основание от 3 до 300 знаков")
    return catalog.require_basis(basis)


def edit_field(db, user, card, field, value):
    catalog.require_card_editor(user, card)
    if field not in FIELDS or card.status == "removed":
        raise HTTPException(409, "Правка недоступна")
    value = value.strip()
    if field == "category":
        value = CATEGORY_NAMES.get(value.casefold(), value.casefold())
        categories = catalog.REVIEW_CATEGORIES if card.lead_finder_review else catalog.HAIR_CATEGORIES
        if value not in categories:
            raise HTTPException(422, "Выберите специализацию из списка")
    if field in {"name", "description"}:
        value = no_contacts(value)
    try:
        copy = catalog.CardCopy.model_validate({
            key: value if key == field else getattr(card, key) for key in catalog.CardCopy.model_fields
        })
    except ValidationError:
        raise HTTPException(422, f"Проверьте значение поля «{FIELDS[field]}»") from None
    new_value = getattr(copy, field)
    if getattr(card, field) != new_value:
        setattr(card, field, new_value)
        catalog.changed(db, card, "edit", user.id, f"Изменено поле «{FIELDS[field]}»", "telegram")


def _link_signature(payload, actor_id):
    key = settings.EXTERNAL_CATALOG_SIGNING_KEY or settings.SECRET_KEY
    return hmac.digest(key.encode(), f"external-tg:{actor_id}:{payload}".encode(), "sha256").hex()


def mini_url(card, actor_id, purpose, argument="0"):
    ttl = INPUT_TTL if purpose == "name" else LINK_TTL
    expires = int((utcnow() + ttl).timestamp())
    payload = f"{purpose}.{card.id}.{card.version}.{argument}.{expires}"
    return _launch_url(payload, actor_id)


def _launch_url(payload, actor_id):
    grant = f"{payload}.{_link_signature(payload, actor_id)}"
    return catalog.absolute_url(MINI_PATH + "?" + urlencode({"grant": grant}))


def manual_url(kind, actor_id, sender):
    expires = int((utcnow() + INPUT_TTL).timestamp())
    return _launch_url(f"manual.{kind}.{sender}.{expires}", actor_id)


def verify_manual_launch(grant, actor_id, sender):
    parts = grant.split(".")
    if len(parts) == 5:
        purpose, kind, chat_id, expires, signature = parts
        if (purpose == "manual" and kind in {"person", "organization"} and chat_id == str(sender)
                and re.fullmatch(r"[1-9][0-9]{0,9}", expires) and int(expires) > utcnow().timestamp()
                and re.fullmatch(r"[0-9a-f]{64}", signature)
                and hmac.compare_digest(signature, _link_signature(".".join(parts[:-1]), actor_id))):
            return kind
    raise HTTPException(403, "Откройте свежую кнопку из личного чата с ботом")


def verify_launch(grant, actor_id):
    parts = grant.split(".")
    if len(parts) != 6:
        raise HTTPException(403, "Откройте свежую кнопку из личного чата с ботом")
    purpose, card, version, argument, expires, signature = parts
    if not (
        purpose in {"name", "source", "post", "ticket"}
        and all(re.fullmatch(r"[1-9][0-9]{0,9}", n) for n in (card, version, expires))
        and re.fullmatch(r"[A-Za-z0-9_-]{1,24}", argument)
        and re.fullmatch(r"[0-9a-f]{64}", signature)
        and int(card) < 2**31
        and int(version) < 2**31
        and int(expires) >= int(utcnow().timestamp())
        and hmac.compare_digest(signature, _link_signature(".".join(parts[:-1]), actor_id))
    ):
        raise HTTPException(403, "Ссылка истекла или принадлежит другому модератору")
    return purpose, int(card), int(version), argument


def telegram_sender(init_data):
    token = settings.EXTERNAL_CATALOG_BOT_TOKEN
    if not token or token.partition(":")[0] == settings.TG_BOT_TOKEN.partition(":")[0]:
        raise HTTPException(404)
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=24)
        fields = dict(pairs)
        given = fields.pop("hash")
        date = int(fields["auth_date"])
        sender_id = json.loads(fields["user"])["id"]
        age = utcnow().timestamp() - date
        if len(pairs) != len(fields) + 1 or not 0 <= age <= INPUT_TTL.total_seconds():
            raise ValueError
        if type(sender_id) is not int or sender_id <= 0 or not re.fullmatch(r"[0-9a-f]{64}", given):
            raise ValueError
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
        calculated = hmac.digest(secret, check_string.encode(), "sha256").hex()
        if not hmac.compare_digest(given, calculated):
            raise ValueError
        return sender_id
    except (ValueError, KeyError, TypeError):
        raise HTTPException(403, "Откройте форму из личного чата с ботом") from None
