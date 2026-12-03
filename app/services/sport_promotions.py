from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select

from app.models.sport import SportParticipant, SportPayment, SportPromotion


class PromotionTerms(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field("", max_length=500)
    code: str | None = Field(None, max_length=64)
    unit: Literal["percent", "rubles"]
    value: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    starts: date
    ends: date
    state: Literal["draft", "enabled", "disabled"] = "draft"
    published: bool = False
    plans: list[str] = Field(default_factory=list, max_length=100)
    variants: list[Literal[3, 6, 8, 12]] = Field(default_factory=list)
    total_limit: int | None = Field(None, gt=0)
    account_limit: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def validate_terms(self):
        self.code = self.code.strip().casefold() if self.code else None
        if not self.name.strip() or self.code == "":
            raise ValueError("Введите название предложения и непустой код")
        if self.starts > self.ends or self.unit == "percent" and self.value > 100:
            raise ValueError("Проверьте даты и размер скидки")
        if not self.code and (self.total_limit or self.account_limit):
            raise ValueError("Лимиты доступны для промокодов")
        return self


def promotion_state(terms, today):
    if terms["state"] != "enabled":
        return {"draft": "Черновик", "disabled": "Отключена"}[terms["state"]]
    if today.isoformat() < terms["starts"]:
        return "Запланирована"
    return "Завершена" if today.isoformat() > terms["ends"] else "Действует"


async def discount_parts(db, club, plan, person_id, today, parts, code, refresh_id, issuing):
    code = (code or "").strip().casefold()
    if club.slug != "sparta":
        if code:
            raise HTTPException(422, "Промокод недоступен в этом клубе")
        return
    query = select(SportPromotion).where(SportPromotion.organization_id == club.id,
            or_(SportPromotion.code.is_(None), SportPromotion.code == code)).order_by(SportPromotion.id)
    if issuing:
        query = query.with_for_update()
    offers = (await db.scalars(query)).all()
    base = sum(Decimal(part["amount"]) for part in parts.values())
    best = None
    best_amount = Decimal(0)
    valid_code = False
    owner = await db.scalar(select(SportParticipant.user_id).where(SportParticipant.id == person_id)) if code and person_id else None
    for offer in offers:
        terms = offer.terms
        if promotion_state(terms, today) != "Действует" or terms["plans"] and plan.code not in terms["plans"]:
            continue
        if terms["variants"] and not all(part.get("lessons") in terms["variants"] for part in parts.values()):
            continue
        if offer.code:
            if terms["account_limit"] and not owner:
                raise HTTPException(422, "Для проверки кода выберите спортсмена")
            expires = func.coalesce(SportPayment.due_date, SportPayment.valid_until)
            used = select(func.count()).select_from(SportPayment).where(
                SportPayment.organization_id == club.id,
                SportPayment.period_parts[SportPayment.month]["promotion"]["id"].as_integer() == offer.id,
                or_(SportPayment.status == "paid", (SportPayment.status == "pending") &
                    or_(expires.is_(None), expires >= today)))
            if refresh_id:
                used = used.where(SportPayment.id != refresh_id)
            if terms["total_limit"] and await db.scalar(used) >= terms["total_limit"]:
                raise HTTPException(409, "Лимит использований промокода исчерпан")
            if terms["account_limit"] and await db.scalar(used.where(SportPayment.client_id == owner)) >= terms["account_limit"]:
                raise HTTPException(409, "Лимит промокода для аккаунта исчерпан")
            valid_code = True
        value = Decimal(terms["value"])
        amount = min(base, value if terms["unit"] == "rubles" else base * value / 100)
        amount = amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        if amount > best_amount:
            best, best_amount = offer, amount
    if code and not valid_code:
        raise HTTPException(422, "Промокод недействителен для этой покупки")
    if best is None:
        return
    if best_amount >= base:
        raise HTTPException(422, "Для бесплатной выдачи обратитесь в клуб")
    remaining_base, remaining_discount = base, best_amount
    for part in parts.values():
        original = Decimal(part["amount"])
        discount = remaining_discount if original == remaining_base else (
            remaining_discount * original / remaining_base).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        part.update(originalAmount=str(original), discount=str(discount), amount=str(original - discount),
                    promotion={"id": best.id, **best.terms})
        remaining_base -= original
        remaining_discount -= discount
