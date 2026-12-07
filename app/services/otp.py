# app/services/otp.py
"""Подтверждение телефона: кодом (SMS/flash-call) или через Telegram-бота.

Код и его состояние живут только в Redis (TTL) — «положили, сравнили,
стёрли», отдельная БД/сервис для этого не нужны. Ранее логика была вынесена
в отдельный микросервис (otp-service); при единственном потребителе (это
приложение) лишний контейнер/БД/секрет только добавляли точку отказа, без
выигрыша в изоляции — поэтому код вернулся внутрь.

Telegram-канал (блок 18): вместо кода запись со status=pending; бот
(app/tg_bot.py) после «Поделиться контактом» переводит её в confirmed —
verify_code для таких записей проверяет статус и совпадение номера,
код не участвует. Запись одноразовая, как и у SMS.
"""
import hashlib
import secrets
import uuid

from app.core.config import settings
from app.core.limiter import get_redis
from app.services.sms_provider import send_otp_code


class OTPError(Exception):
    """Хранилище кодов недоступно или код не удалось отправить."""


def _mask_phone(phone: str) -> str:
    return phone[:-4] + "**" + phone[-2:] if len(phone) > 6 else phone


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _key(request_id: str) -> str:
    return f"otp:{request_id}"


async def send_code(phone: str, *, registration: tuple[str, str] | None = None) -> dict:
    """Генерирует код, кладёт его хеш в Redis с TTL и отправляет через SMS-провайдер."""
    if not settings.OTP_ENABLED:
        # Временный обход (см. Settings.OTP_ENABLED) — провайдер ещё не подключён.
        return {
            "request_id": "otp-disabled",
            "masked_phone": _mask_phone(phone),
            "expires_in_seconds": settings.OTP_TTL_MINUTES * 60,
        }

    code = "".join(str(secrets.randbelow(10)) for _ in range(settings.OTP_LENGTH))
    request_id, context = registration or (str(uuid.uuid4()), "")

    code = await send_otp_code(phone, code, settings.OTP_METHOD)
    if code is None:
        raise OTPError("Не удалось отправить код")

    try:
        await _store(request_id, context, phone_hash=_hash(phone), code_hash=_hash(code + phone), attempts=0)
    except Exception as e:
        raise OTPError(f"Хранилище кодов недоступно: {e}") from e

    return {
        "request_id": request_id,
        "masked_phone": _mask_phone(phone),
        "expires_in_seconds": settings.OTP_TTL_MINUTES * 60,
        "delivery_method": settings.OTP_METHOD,
        # Код в открытом виде — ТОЛЬКО в mock-режиме и НИКОГДА в production
        # (вторая линия к guard'у в config: иначе код на чужой номер получает
        # любой, кто его запросил). Для разработки/smoke-тестов.
        "dev_code": code
        if settings.SMS_MODE == "mock" and settings.ENVIRONMENT != "production"
        else None,
    }


TG_STATUS_PENDING = "pending"
TG_STATUS_CONFIRMED = "confirmed"

# Каналы-мессенджеры: у обоих одна механика — бот просит «Поделиться
# контактом», платформа отдаёт верифицированный номер, код не участвует.
MESSENGER_CHANNELS = ("telegram", "max")


def messenger_deep_link(channel: str, request_id: str) -> str:
    """Ссылка, открывающая бота канала с токеном верификации."""
    if channel == "telegram":
        return f"https://t.me/{settings.TG_BOT_USERNAME}?start={request_id}"
    return f"https://max.ru/{settings.MAX_BOT_USERNAME}?start={request_id}"


async def start_messenger_verification(
    phone: str, channel: str, *, registration: tuple[str, str] | None = None,
) -> dict:
    """Создаёт ожидающую запись для подтверждения через бота мессенджера.

    request_id (uuid4) — одновременно и токен deep link'а: энтропии больше,
    чем у SMS-кода, живёт OTP_TTL_MINUTES и одноразов.
    """
    if channel not in MESSENGER_CHANNELS:
        raise OTPError(f"Неизвестный канал подтверждения: {channel}")

    request_id, context = registration or (str(uuid.uuid4()), "")
    try:
        await _store(
            request_id, context, phone_hash=_hash(phone), channel=channel,
            status=TG_STATUS_PENDING, attempts=0,
        )
    except Exception as e:
        raise OTPError(f"Хранилище кодов недоступно: {e}") from e

    return {
        "request_id": request_id,
        "deep_link": messenger_deep_link(channel, request_id),
        "masked_phone": _mask_phone(phone),
        "expires_in_seconds": settings.OTP_TTL_MINUTES * 60,
    }


async def start_tg_verification(phone: str) -> dict:
    """Совместимость: телеграмовский канал через общий механизм."""
    return await start_messenger_verification(phone, "telegram")


async def _store(request_id: str, context: str, **fields) -> None:
    async with get_redis().pipeline() as pipe:
        pipe.hset(_key(request_id), mapping={**fields, "registration_context": context})
        pipe.expire(_key(request_id), settings.OTP_TTL_MINUTES * 60)
        await pipe.execute()


def _tg_chat_key(phone: str) -> str:
    return f"otp:tg-chat:{_hash(phone)}"


async def save_tg_chat_id(phone_hash: str, chat_id: int) -> None:
    """Бот запоминает chat_id подтвердившего номер (ключ по хешу телефона).

    Живёт 1 час: за это время пользователь должен успеть дорегистрироваться —
    тогда pop_tg_chat_id() перенесёт привязку в users.tg_chat_id.
    """
    try:
        r = get_redis()
        await r.set(f"otp:tg-chat:{phone_hash}", chat_id, ex=3600)
    except Exception as e:
        raise OTPError(f"Хранилище кодов недоступно: {e}") from e


async def pop_tg_chat_id(phone: str) -> int | None:
    """Забирает (одноразово) chat_id, сохранённый ботом при подтверждении.

    Ошибки Redis глотаем: привязка Telegram — приятный бонус, а не условие
    регистрации; не привязалось сейчас — привяжется через /start в боте.
    """
    try:
        r = get_redis()
        key = _tg_chat_key(phone)
        value = await r.get(key)
        if value is None:
            return None
        await r.delete(key)
        return int(value)
    except Exception:
        return None


def _max_chat_key(phone: str) -> str:
    return f"otp:max-chat:{_hash(phone)}"


async def save_max_chat_id(phone_hash: str, chat_id: int) -> None:
    """Зеркало save_tg_chat_id для MAX: бот запоминает chat_id подтвердившего
    номер, регистрация переносит его в users.max_chat_id (pop_max_chat_id)."""
    try:
        r = get_redis()
        await r.set(f"otp:max-chat:{phone_hash}", chat_id, ex=3600)
    except Exception as e:
        raise OTPError(f"Хранилище кодов недоступно: {e}") from e


async def pop_max_chat_id(phone: str) -> int | None:
    """Зеркало pop_tg_chat_id для MAX. Ошибки Redis глотаем — привязка бонус,
    а не условие регистрации."""
    try:
        r = get_redis()
        key = _max_chat_key(phone)
        value = await r.get(key)
        if value is None:
            return None
        await r.delete(key)
        return int(value)
    except Exception:
        return None


async def get_tg_status(request_id: str) -> str:
    """pending | confirmed | not_found (нет записи, истекла или не мессенджер).

    Имя историческое (первый канал был Telegram) — обслуживает оба канала.
    """
    try:
        r = get_redis()
        record = await r.hgetall(_key(request_id))
    except Exception as e:
        raise OTPError(f"Хранилище кодов недоступно: {e}") from e

    if not record or record.get("channel") not in MESSENGER_CHANNELS:
        return "not_found"
    return record.get("status", TG_STATUS_PENDING)


def _registration_key(context: str) -> str:
    return f"registration:otp:{context}"


_CONFIRM_CONTACT = """
local key = KEYS[1]
if redis.call('HGET', key, 'status') ~= 'pending'
    or redis.call('HGET', key, 'phone_hash') ~= ARGV[1]
    or redis.call('HGET', key, 'channel') ~= ARGV[2] then
    return 0
end
local session = redis.call('HGET', key, 'registration_context')
if session and session ~= '' and redis.call('GET', 'registration:otp:' .. session) ~= ARGV[3] then
    return 0
end
redis.call('HSET', key, 'status', 'confirmed')
redis.call('SET', KEYS[2], ARGV[4], 'EX', 3600)
return 1
"""


async def confirm_messenger_contact(request_id: str, phone_hash: str, channel: str, chat_id: int) -> bool:
    """Сохраняет контакт и подтверждение вместе, пока попытка ещё действует."""
    chat_prefix = "tg" if channel == "telegram" else "max"
    return bool(await get_redis().eval(
        _CONFIRM_CONTACT, 2, _key(request_id), f"otp:{chat_prefix}-chat:{phone_hash}",
        phone_hash, channel, request_id, chat_id,
    ))


# Одна форма держит только последнюю попытку. Смена номера и отмена
# отзывают и ожидающий запрос, и уже подтверждённый результат.
_REPLACE_REGISTRATION = """
local previous = redis.call('GET', KEYS[1])
if previous then redis.call('DEL', 'otp:' .. previous) end
if ARGV[1] == '' then
    redis.call('DEL', KEYS[1])
else
    redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
end
return 1
"""


async def replace_registration(context: str, *, start: bool = False) -> str:
    request_id = str(uuid.uuid4()) if start else ""
    try:
        await get_redis().eval(
            _REPLACE_REGISTRATION, 1, _registration_key(context), request_id, settings.OTP_TTL_MINUTES * 60,
        )
    except Exception as e:
        raise OTPError("Сервис подтверждения временно недоступен") from e
    return request_id


# Проверка, изменение числа попыток и потребление выполняются атомарно.
# Проверенный веб-результат живёт до конца исходного TTL кода или контакта.
_VERIFY = """
local key = KEYS[1]
local context = ARGV[3]
local mode = ARGV[4]
if redis.call('HGET', key, 'phone_hash') ~= ARGV[1]
    or (redis.call('HGET', key, 'registration_context') or '') ~= context
    or (#KEYS == 2 and redis.call('GET', KEYS[2]) ~= ARGV[5]) then
    return 'expired'
end
local verified = redis.call('HEXISTS', key, 'web_verified') == 1
if mode == 'consume' then
    if not verified then return 'expired' end
    redis.call('DEL', key, KEYS[2])
    return 'confirmed'
end
if verified then return 'confirmed' end
local channel = redis.call('HGET', key, 'channel')
if channel == 'telegram' or channel == 'max' then
    if redis.call('HGET', key, 'status') ~= 'confirmed' then return 'pending' end
else
    if ARGV[2] == '' then return 'wrong_code' end
    local attempts = tonumber(redis.call('HGET', key, 'attempts') or '0')
    if attempts >= tonumber(ARGV[6]) then
        redis.call('DEL', key)
        return 'expired'
    end
    if redis.call('HGET', key, 'code_hash') ~= ARGV[2] then
        redis.call('HINCRBY', key, 'attempts', 1)
        return 'wrong_code'
    end
end
if context == '' then
    redis.call('DEL', key)
else
    redis.call('HSET', key, 'web_verified', 1)
    redis.call('HDEL', key, 'code_hash')
end
return 'confirmed'
"""


async def _verify(request_id: str, code: str, phone: str, context: str, mode: str) -> str:
    if not settings.OTP_ENABLED:
        return "confirmed"
    if not request_id:
        return "expired"
    keys = [_key(request_id)]
    if context:
        keys.append(_registration_key(context))
    try:
        return await get_redis().eval(
            _VERIFY, len(keys), *keys, _hash(phone), _hash(code + phone) if code else "",
            context, mode, request_id, settings.MAX_VERIFY_ATTEMPTS,
        )
    except Exception as e:
        raise OTPError("Сервис подтверждения временно недоступен") from e


async def verify_registration(context: str, request_id: str, code: str, phone: str) -> str:
    return await _verify(request_id, code, phone, context, "verify")


async def consume_registration(context: str, request_id: str, phone: str) -> bool:
    return await _verify(request_id, "", phone, context, "consume") == "confirmed"


async def verify_code(request_id: str, code: str, phone: str) -> bool:
    """Одноразовое подтверждение в действующих API и запасной форме."""
    return await _verify(request_id, code, phone, "", "verify") == "confirmed"
