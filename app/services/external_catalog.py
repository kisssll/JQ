"""Переходы внешней карточки. Веб и Telegram используют одну транзакцию на действие."""

from datetime import date
import re
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from sqlalchemy.orm import load_only

from app.core.config import settings
from app.models.external_catalog import ExternalCard, ExternalEvent, ExternalGalleryPhoto, ExternalRequest
from app.models.models import Salon, SalonMember, SalonRole, User
from app.web.cities import normalize_city
from app.web.service_categories import SERVICE_CATEGORY_GROUPS

HAIR_CATEGORIES = {
    "strizhki", "okrashivanie", "ukladka", "narashchivanie_volos", "boroda",
}
REVIEW_CATEGORIES = {slug for slug, _, _ in SERVICE_CATEGORY_GROUPS}
REVIEW_PLACEHOLDER = "Описание и перечень услуг уточняются перед публикацией."
SYNTHETIC_VK_MIN = 9_000_000_000_000_000_000
MANUAL_CREATE = "manual_create"
STATUS_LABELS = {
    "draft": "Черновик", "published": "Опубликован", "skipped": "Пропущен",
    "hidden": "Скрыт", "removed": "Снят",
}
TRANSITIONS = {
    "publish": ({"draft", "hidden"}, "published", "Опубликовать"),
    "skip": ({"draft"}, "skipped", "Пропустить"),
    "hide": ({"published"}, "hidden", "Скрыть"),
    "reopen": ({"skipped"}, "draft", "Вернуть в очередь"),
}


class CardCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=120)
    city: str = Field(min_length=2, max_length=100)
    category: str = Field(min_length=1, max_length=40)
    announced_on: date
    description: str = Field(min_length=12, max_length=420)

    @model_validator(mode="after")
    def normalize(self):
        if self.category not in REVIEW_CATEGORIES | {"unclassified"}:
            raise ValueError("Проверьте специализацию")
        city = normalize_city(self.city)
        if not city:
            raise ValueError("Город должен быть в справочнике Руми")
        self.city = city
        if self.announced_on > date.today() or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", self.name + self.description):
            raise ValueError("Проверьте дату и текст карточки")
        return self


class Candidate(CardCopy):
    kind: Literal["person", "organization"]
    vk_id: Annotated[int, Field(gt=0, le=2**63 - 1, strict=True)]
    synthetic: bool
    lead_finder_review: bool = False
    lead_finder_touched: bool = False
    vk_kind: Literal["personal", "community"] | None = None
    source_post: str | None = Field(default=None, pattern=r"^wall-?[1-9][0-9]{0,18}_[1-9][0-9]{0,18}$")

    @model_validator(mode="after")
    def synthetic_source(self):
        if not self.lead_finder_review and (self.lead_finder_touched or self.category not in HAIR_CATEGORIES):
            raise ValueError("Категория или приоритет не подходят обычному импорту")
        if self.vk_kind is None:
            self.vk_kind = "community" if self.kind == "organization" else "personal"
        if self.kind == "organization" and self.vk_kind != "community":
            raise ValueError("Для салона укажите официальное сообщество")
        if self.synthetic and self.source_post:
            raise ValueError("У вымышленного профиля нет объявления ВКонтакте")
        if self.synthetic != (self.vk_id >= SYNTHETIC_VK_MIN):
            raise ValueError("Для вымышленных источников предусмотрен отдельный диапазон VK ID")
        return self

    @property
    def source_url(self):
        if self.source_post:
            return f"https://vk.com/{self.source_post}"
        return profile_url(self)


def profile_url(card):
    prefix = "club" if card.vk_kind == "community" else "id"
    return f"https://vk.com/{prefix}{card.vk_id}"


def gate():
    if not settings.EXTERNAL_CATALOG_ENABLED:
        raise HTTPException(404)


def in_pilot(card):
    return card.synthetic or settings.EXTERNAL_CATALOG_ALLOW_REAL


def is_moderator(user):
    return bool(user and user.is_active and user.id in settings.EXTERNAL_CATALOG_MODERATORS.values())


def is_review_operator(user):
    return bool(user and user.is_active and user.id in settings.EXTERNAL_CATALOG_REVIEW_OPERATORS.values())


def require_card_editor(user, card):
    if card.lead_finder_review and card.status == "draft":
        gate()
        if not is_review_operator(user):
            raise HTTPException(403, "Требуется роль оператора дневного обзора")
    else:
        require_moderator(user)


async def telegram_review_operator(db, sender_id, chat_id):
    actor_id = settings.EXTERNAL_CATALOG_REVIEW_OPERATORS.get(sender_id)
    if not settings.EXTERNAL_CATALOG_ENABLED or sender_id != chat_id or not actor_id:
        return None
    user = await db.get(User, actor_id, options=(load_only(User.id, User.is_active),))
    return user if is_review_operator(user) else None


def require_moderator(user):
    gate()
    if not is_moderator(user):
        raise HTTPException(403, "Требуется доступ к модерации")


async def telegram_moderator(db, sender_id, chat_id):
    actor_id = settings.EXTERNAL_CATALOG_MODERATORS.get(sender_id)
    if not settings.EXTERNAL_CATALOG_ENABLED or sender_id != chat_id or not actor_id:
        return None
    user = await db.get(User, actor_id)
    return user if is_moderator(user) else None


def audit(db, card, action, actor_id, basis, channel="web"):
    db.add(ExternalEvent(card_id=card.id, actor_id=actor_id, version=card.version,
                         action=action, basis=basis, channel=channel))


def changed(db, card, action, actor_id, basis, channel="web"):
    card.version += 1
    audit(db, card, action, actor_id, basis, channel)


async def manual_creation(db, card_id):
    return await db.scalar(select(ExternalEvent).where(
        ExternalEvent.card_id == card_id, ExternalEvent.version == 1, ExternalEvent.action == MANUAL_CREATE,
    ))


async def get_card(db, card_id, *, lock=False):
    gate()
    stmt = select(ExternalCard).where(ExternalCard.id == card_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    card = await db.scalar(stmt)
    if not card or not in_pilot(card):
        raise HTTPException(404, "Карточка недоступна")
    return card


async def import_candidates(db, candidates):
    gate()
    if any(not c.synthetic for c in candidates) and not settings.EXTERNAL_CATALOG_ALLOW_REAL:
        raise HTTPException(403, "Доступен импорт вымышленных профилей")
    results = []
    # Единый порядок блокировок для параллельных пакетных импортов.
    for candidate in sorted(candidates, key=lambda c: (c.vk_kind, c.vk_id)):
        values = candidate.model_dump(exclude={"source_post"}) | {"source_url": candidate.source_url}
        inserted = await db.scalar(
            insert(ExternalCard).values(**values)
            .on_conflict_do_nothing(constraint="uq_external_card_source").returning(ExternalCard)
        )
        if inserted:
            audit(db, inserted, "import", None, "Получен черновик из Lead Finder", "import")
            results.append((inserted, "created"))
            continue
        card = await db.scalar(select(ExternalCard).where(
            ExternalCard.vk_kind == candidate.vk_kind, ExternalCard.vk_id == candidate.vk_id,
        ).with_for_update().execution_options(populate_existing=True))
        if await manual_creation(db, card.id):
            results.append((card, "unchanged"))
            continue
        if card.kind != candidate.kind and not candidate.lead_finder_review:
            raise HTTPException(409, "Категория владельца уже зафиксирована для этого VK-профиля")
        if card.synthetic != candidate.synthetic:
            raise HTTPException(409, "Источник уже есть в другом режиме пилота")
        if candidate.lead_finder_review or card.lead_finder_review:
            if card.status == "draft" and candidate.lead_finder_review:
                promoted = not card.lead_finder_review or (
                    candidate.lead_finder_touched and not card.lead_finder_touched)
                if promoted:
                    card.lead_finder_review = True
                    card.lead_finder_touched = card.lead_finder_touched or candidate.lead_finder_touched
                    changed(db, card, "import", None, "Карточка добавлена в дневной обзор", "import")
                    results.append((card, "updated"))
                    continue
            results.append((card, "unchanged"))
            continue
        if card.status in {"draft", "skipped"} and any(getattr(card, k) != v for k, v in values.items()):
            if card.source_url != candidate.source_url:
                await revoke_gallery(db, card)
            for key, value in values.items():
                setattr(card, key, value)
            card.status = "draft"
            changed(db, card, "import", None, "Lead Finder обновил черновик", "import")
            results.append((card, "updated"))
        else:
            results.append((card, "unchanged"))
    await db.commit()
    return [{"id": c.id, "status": c.status, "result": result} for c, result in results]


def pending_request():
    return exists().where(ExternalRequest.card_id == ExternalCard.id, ExternalRequest.decision.is_(None))


def queue_query():
    stmt = select(ExternalCard).where(or_(and_(ExternalCard.status == "draft", ~ExternalCard.lead_finder_review),
                                        pending_request()))
    if not settings.EXTERNAL_CATALOG_ALLOW_REAL:
        stmt = stmt.where(ExternalCard.synthetic.is_(True))
    return stmt.order_by(pending_request().desc(), ExternalCard.announced_on.desc(), ExternalCard.id)


async def available_actions(db, card):
    actions = [key for key, (statuses, _, _) in TRANSITIONS.items() if card.status in statuses]
    if card.lead_finder_review:
        actions = [action for action in actions if action not in {"publish", "reopen", "skip"}]
    if card.status == "hidden" and "publish" in actions:
        removal_open = await db.scalar(select(exists().where(
            ExternalRequest.card_id == card.id, ExternalRequest.kind == "removal",
            ExternalRequest.decision.is_(None),
        )))
        if removal_open:
            actions.remove("publish")
    return actions


def check_version(card, version):
    if card.version != version:
        raise HTTPException(409, f"Карточка изменилась. Статус: {STATUS_LABELS[card.status]}")


def require_basis(basis):
    basis = basis.strip()
    if not 3 <= len(basis) <= 1500 or "\0" in basis:
        raise HTTPException(422, "Укажите основание (от 3 до 1500 знаков)")
    return basis


async def moderate(db, user, card_id, version, action, *, basis="", channel="web", commit=True):
    require_moderator(user)
    card = await get_card(db, card_id, lock=True)
    check_version(card, version)
    if action not in await available_actions(db, card):
        raise HTTPException(409, f"Действие недоступно. Статус: {STATUS_LABELS[card.status]}")
    basis = require_basis(basis)
    if action == "hide":
        await revoke_gallery(db, card)
    card.status = TRANSITIONS[action][1]
    changed(db, card, action, user.id, basis, channel)
    if commit:
        await db.commit()
    else:
        await db.flush()
    return card


async def revoke_gallery(db, card):
    # Записи о снятии сохраняются, чтобы повторный импорт не вернул те же кадры.
    await db.execute(update(ExternalGalleryPhoto).where(
        ExternalGalleryPhoto.card_id == card.id, ExternalGalleryPhoto.state != "removed",
    ).values(state="removed", jpeg=None, vk_image_url=None, vk_target_url=None))


async def remove_card(db, card, actor_id, basis, *, action="remove", channel="web"):
    await revoke_gallery(db, card)
    card.status = "removed"
    card.salon_id = None
    changed(db, card, action, actor_id, basis, channel)
    # Снятие завершает все обращения по карточке и блокирует повторную публикацию.
    pending = await db.scalars(select(ExternalRequest).where(
        ExternalRequest.card_id == card.id, ExternalRequest.decision.is_(None),
    ))
    for ticket in pending:
        ticket.decision = "approved" if ticket.kind == "removal" else "rejected"
        audit(db, card, "close_request", actor_id, f"Обращение №{ticket.id}: {ticket.decision}", channel)


async def request_card(db, user, card_id, kind, basis, vk_id=None):
    card = await get_card(db, card_id, lock=True)
    if kind == "removal" and card.owner_id == user.id and card.status in {"published", "hidden"}:
        await remove_card(db, card, user.id, "Снято подтверждённым владельцем")
        await db.commit()
        return "removed"
    if card.status != "published" and not (kind == "removal" and card.status == "hidden"):
        raise HTTPException(404, "Карточка недоступна")
    if kind == "claim" and card.owner_id is not None:
        if card.owner_id == user.id:
            return "owner"
        raise HTTPException(409, "У карточки уже есть подтверждённый владелец")
    if kind == "claim" and card.kind == "person" and card.vk_kind == "personal" and vk_id == card.vk_id:
        card.owner_id = user.id
        changed(db, card, "claim_vk", user.id, "Совпал VK ID из свежего входа")
        await close_other_claims(db, card, user.id)
        await db.commit()
        return "owner"
    already = await db.scalar(select(ExternalRequest.id).where(
        ExternalRequest.card_id == card.id, ExternalRequest.user_id == user.id,
        ExternalRequest.kind == kind, ExternalRequest.decision.is_(None),
    ))
    if already is None:
        ticket = ExternalRequest(card_id=card.id, user_id=user.id, kind=kind, basis=require_basis(basis))
        db.add(ticket)
        await db.flush()
        changed(db, card, f"request_{kind}", user.id, f"Открыто обращение №{ticket.id}")
        await db.commit()
    return "queued"


async def close_other_claims(db, card, actor_id, *, channel="web"):
    pending = await db.scalars(select(ExternalRequest).where(
        ExternalRequest.card_id == card.id, ExternalRequest.kind == "claim",
        ExternalRequest.decision.is_(None),
    ))
    for ticket in pending:
        ticket.decision = "approved" if ticket.user_id == card.owner_id else "rejected"
        audit(db, card, "close_request", actor_id, f"Обращение №{ticket.id}: {ticket.decision}", channel)


async def resolve_request(db, user, card, request_id, decision, basis, *, channel="web", commit=True):
    require_moderator(user)
    basis = require_basis(basis)
    if decision not in {"approved", "rejected"}:
        raise HTTPException(422, "Действие недоступно")
    ticket = await db.scalar(select(ExternalRequest).where(
        ExternalRequest.id == request_id, ExternalRequest.card_id == card.id,
        ExternalRequest.decision.is_(None),
    ))
    if not ticket or card.status not in {"published", "hidden"}:
        raise HTTPException(409, "Обращение уже закрыто")
    if decision == "approved" and ticket.kind == "claim":
        requester = await db.get(User, ticket.user_id) if ticket.user_id else None
        if not requester or not requester.is_active or card.owner_id not in {None, requester.id}:
            raise HTTPException(409, "Подтверждение владения недоступно")
        card.owner_id = requester.id
    ticket.decision = decision
    changed(db, card, f"{ticket.kind}_{decision}", user.id, f"Обращение №{ticket.id}. {basis}", channel)
    if decision == "approved" and ticket.kind == "claim":
        await close_other_claims(db, card, user.id, channel=channel)
    if decision == "approved" and ticket.kind == "removal":
        await remove_card(db, card, user.id, basis, channel=channel)
    if commit:
        await db.commit()
    else:
        await db.flush()


async def owned_salons(db, user_id):
    return (await db.scalars(select(Salon).join(SalonMember, SalonMember.salon_id == Salon.id).where(
        SalonMember.user_id == user_id, SalonMember.is_active.is_(True),
        SalonMember.role == SalonRole.OWNER, Salon.is_active.is_(True),
    ).order_by(Salon.name))).all()


def absolute_url(path):
    base = f"https://{settings.BEAUTY_HOST}" if settings.BEAUTY_HOST else settings.PUBLIC_BASE_URL
    return base.rstrip("/") + path


def public_card_sql(alias="e"):
    """Алиас передаёт вызывающий запрос, пользовательских значений здесь нет."""
    scope = "" if settings.EXTERNAL_CATALOG_ALLOW_REAL else f" AND {alias}.synthetic"
    return f"{alias}.status = 'published'{scope}"
