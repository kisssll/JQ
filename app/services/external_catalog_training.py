"""Личный учебный черновик в Redis, отдельно от карточек, ролей и очереди."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hmac
import json
import secrets
from urllib.parse import urlencode

from fastapi import HTTPException

from app.core.config import settings
from app.core.limiter import get_redis
from app.services import external_catalog as catalog
from app.services import external_catalog_telegram as tg

CITIES = {"tomsk": "Томск", "novosibirsk": "Новосибирск"}
NAME = "Учебная студия «Бумажные локоны»"
DESCRIPTION = "Вымышленная студия стрижек и укладок для тренировки модераторов."
REASONS = {"consent": "Учебное согласие владельца", "agreement": "Учебная договорённость с представителем"}
CLOSED = "Учебный режим закрыт."
STALE = "Кнопка устарела. Вернитесь в учебный режим."


def seconds_left():
    if not (settings.EXTERNAL_CATALOG_ENABLED and settings.EXTERNAL_CATALOG_TRAINING_STAGE):
        return 0
    try:
        until = datetime.fromisoformat(settings.EXTERNAL_CATALOG_TRAINING_UNTIL)
    except ValueError:
        return 0
    if until.utcoffset() != timezone.utc.utcoffset(None):
        return 0
    return max(0, int((until - tg.utcnow()).total_seconds()))


def _digest(purpose, data):
    return hmac.digest(settings.SECRET_KEY.encode(), f"external-training:{purpose}:{data}".encode(), "sha256").hex()


def _key(sender):
    return "external-training:" + _digest("key", f"{settings.EXTERNAL_CATALOG_TRAINING_UNTIL}:{sender}")


@dataclass
class Session:
    nonce: str
    revision: int = 1
    city: str = "Томск"
    gallery: bool = False
    status: str = "draft"
    basis: str = ""

    @classmethod
    def new(cls):
        return cls(secrets.token_urlsafe(12))

    def action(self, name):
        return f"learn:{name}:{self.nonce}:{self.revision}"


async def get(sender):
    raw = await get_redis().get(_key(sender))
    return Session(**json.loads(raw)) if raw else None


async def save(sender, session):
    ttl = seconds_left()
    if not ttl:
        raise HTTPException(403, CLOSED)
    # Запись сериализована блокировкой курсора поллера. Mini App читает состояние.
    await get_redis().set(_key(sender), json.dumps(asdict(session), ensure_ascii=False), ex=ttl)


def mini_url(sender, session, screen):
    expires = int(tg.utcnow().timestamp()) + min(seconds_left(), int(tg.LINK_TTL.total_seconds()))
    payload = f"learn.{session.nonce}.{session.revision}.{screen}.{expires}"
    grant = f"{payload}.{_digest('url', f'{sender}:{payload}')}"
    return catalog.absolute_url(tg.MINI_PATH + "?" + urlencode({"grant": grant}))


async def verify_mini(grant, sender):
    if not seconds_left():
        raise HTTPException(403, CLOSED)
    parts = grant.split(".")
    if len(parts) != 6:
        raise HTTPException(403, STALE)
    purpose, nonce, revision, screen, expires, signature = parts
    if not (
        purpose == "learn" and screen in {"source", "preview", "gallery", "result"}
        and expires.isascii() and expires.isdecimal() and len(expires) <= 12
        and int(expires) > int(tg.utcnow().timestamp())
        and signature.isascii() and len(signature) == 64
        and hmac.compare_digest(signature, _digest("url", f"{sender}:{'.'.join(parts[:-1])}"))
    ):
        raise HTTPException(403, STALE)
    session = await get(sender)
    if not session or (session.nonce, str(session.revision)) != (nonce, revision) or session.status == "removed":
        raise HTTPException(409, STALE)
    if screen == "result" and session.status != "published":
        raise HTTPException(409, STALE)
    return session, screen
