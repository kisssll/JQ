"""Одноразовый запрос входа, общий для сайта и MAX-бота."""
import hashlib
import hmac
import json
import re
import secrets

from maxapi.types.attachments.attachment import ContactAttachmentPayload
from maxapi.utils.vcf import parse_vcf_info
from redis.exceptions import WatchError

from app.core.config import settings
from app.core.limiter import get_redis
from app.schemas.user import try_normalize_phone

TTL = 300
PENDING_PREFIX = "web-login:"
_CODE = re.compile(r"[A-Za-z0-9_-]{22}")


def bot_url() -> str:
    """Ссылка появляется только при отдельно настроенном входе."""
    username = settings.MAX_BOT_USERNAME.strip().removeprefix("@")
    if settings.MAX_LOGIN_ENABLED and settings.MAX_BOT_TOKEN.strip() and re.fullmatch(r"[A-Za-z0-9_]+", username):
        return f"https://max.ru/{username}"
    return ""


def _key(code: str) -> str:
    return f"auth:max-login:{code}"


def _digest(proof: str) -> str:
    return hashlib.sha256(proof.encode()).hexdigest()


async def start(phone: str, host: str, target: str) -> tuple[str, str]:
    code = secrets.token_urlsafe(16)
    proof = secrets.token_urlsafe(32)
    record = {"phone": phone, "host": host, "target": target, "proof": _digest(proof)}
    await get_redis().set(_key(code), json.dumps(record), ex=TTL)
    return code, proof


async def pair(code: str, pending_key: str, chat_id: int, user_id: int, timestamp: int) -> bool:
    if not _CODE.fullmatch(code):
        return False

    key = _key(code)
    async with get_redis().pipeline() as pipe:
        try:
            await pipe.watch(key, pending_key)
            raw = await pipe.get(key)
            ttl = await pipe.pttl(key)
            if raw is None or ttl <= 0:
                return False
            record = json.loads(raw)
            if record.get("confirmed") or record.get("user_id", user_id) != user_id:
                return False

            record.update(chat_id=chat_id, user_id=user_id, timestamp=timestamp)
            pipe.multi()
            pipe.set(key, json.dumps(record), xx=True, keepttl=True)
            pipe.psetex(pending_key, ttl, PENDING_PREFIX + code)
            await pipe.execute()
            return True
        except WatchError:
            return False


def verified_phone(payload: ContactAttachmentPayload, user_id: int) -> str | None:
    """Проверяем подпись исходного vCard по документации MAX."""
    if not isinstance(payload, ContactAttachmentPayload) or not payload.vcf_info or not payload.hash:
        return None
    if not payload.max_info or payload.max_info.user_id != user_id:
        return None
    vcard = payload.vcf_info.replace(r"\r\n", "\r\n")
    expected = hmac.new(settings.MAX_BOT_TOKEN.encode(), vcard.encode(), "sha256").hexdigest()
    if not hmac.compare_digest(expected.encode(), payload.hash.encode()):
        return None
    return try_normalize_phone(parse_vcf_info(vcard).phone or "")


async def confirm(
    code: str, pending_key: str, phone: str, chat_id: int, user_id: int, timestamp: int,
) -> str:
    key = _key(code)
    async with get_redis().pipeline() as pipe:
        try:
            await pipe.watch(key, pending_key)
            raw = await pipe.get(key)
            pending = await pipe.get(pending_key)
            if raw is None or pending != PENDING_PREFIX + code:
                return "expired"
            record = json.loads(raw)
            if (
                record.get("confirmed")
                or record["chat_id"] != chat_id
                or record["user_id"] != user_id
                or timestamp < record["timestamp"]
            ):
                return "expired"
            if record["phone"] != phone:
                return "wrong_phone"

            record["confirmed"] = True
            pipe.multi()
            pipe.set(key, json.dumps(record), xx=True, keepttl=True)
            pipe.delete(pending_key)
            await pipe.execute()
            return "confirmed"
        except WatchError:
            return "expired"


async def consume(code: str, proof: str, host: str, *, cancel: bool) -> dict | None:
    """Чужой браузер не может ни забрать, ни отменить запрос."""
    if not proof or not _CODE.fullmatch(code):
        return None

    key = _key(code)
    async with get_redis().pipeline() as pipe:
        try:
            await pipe.watch(key)
            raw = await pipe.get(key)
            if raw is None:
                return None
            record = json.loads(raw)
            if record["host"] != host or not secrets.compare_digest(record["proof"], _digest(proof)):
                return None
            if cancel or record.get("confirmed"):
                pipe.multi()
                pipe.delete(key)
                await pipe.execute()
            return record
        except WatchError:
            return None
