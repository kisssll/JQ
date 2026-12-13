"""Создание черновика оператором с сохранением происхождения в аудите."""

from datetime import date
import re

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.external_catalog import ExternalCard
from app.services import external_catalog as catalog
from app.services import external_catalog_telegram as tg

TYPES = {"organization": "Салон", "person": "Соло-мастер"}
VK_PROFILE = re.compile(r"https://vk\.com/(id|club|public)([1-9][0-9]{0,18})/?")


def require_operator(user):
    catalog.gate()
    if not catalog.is_review_operator(user):
        raise HTTPException(403, "Требуется роль оператора")


def parse_candidate(kind, fields):
    if set(fields) != {"source", "name", "city", "category", "description"}:
        raise HTTPException(422, "Заполните все поля карточки")
    match = VK_PROFILE.fullmatch(fields["source"].strip())
    if not match or (match[1] == "id") != (kind == "person") or int(match[2]) >= 2**63:
        hint = "https://vk.com/id123" if kind == "person" else "https://vk.com/club123 или https://vk.com/public123"
        raise HTTPException(422, f"Укажите ссылку с числовым ID в формате {hint}")
    vk_id = int(match[2])
    try:
        return catalog.Candidate(
            kind=kind, vk_id=vk_id, synthetic=vk_id >= catalog.SYNTHETIC_VK_MIN,
            name=tg.no_contacts(fields["name"]), city=fields["city"], category=fields["category"],
            description=tg.no_contacts(fields["description"]), announced_on=date.today(),
        )
    except ValidationError:
        raise HTTPException(422, "Проверьте название, город, специализацию и описание") from None


async def create_draft(db, user, kind, fields):
    require_operator(user)
    candidate = parse_candidate(kind, fields)
    if not catalog.in_pilot(candidate):
        raise HTTPException(403, "Доступно создание вымышленных профилей")
    values = candidate.model_dump(exclude={"source_post"}) | {"source_url": candidate.source_url}
    card = await db.scalar(insert(ExternalCard).values(**values).on_conflict_do_nothing(
        constraint="uq_external_card_source",
    ).returning(ExternalCard))
    created = card is not None
    if created:
        catalog.audit(db, card, catalog.MANUAL_CREATE, user.id, "Черновик добавлен оператором вручную", "telegram")
    else:
        card = await db.scalar(select(ExternalCard).where(
            ExternalCard.vk_kind == candidate.vk_kind, ExternalCard.vk_id == candidate.vk_id,
        ).with_for_update())
        event = await catalog.manual_creation(db, card.id)
        if not event or event.actor_id != user.id or card.status != "draft":
            raise HTTPException(409, "Карточка для этого VK-профиля уже существует")
    await db.commit()
    return card, created
