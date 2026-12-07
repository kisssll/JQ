# app/api/v1/endpoints/admin.py
"""Действия администратора. Все эндпоинты — только для роли ADMIN (cookie-auth),
каждое изменяющее действие пишется в admin_audit. Защиты: нельзя тронуть себя и
нельзя оставить платформу без активного админа.
"""
import html
import logging
import secrets
from datetime import datetime, timezone
from typing import Optional, List
from urllib.parse import quote

logger = logging.getLogger(__name__)

from fastapi import HTTPException, APIRouter, Depends, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, func, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.models import (
    User, UserRole, Salon, Master, Service, Booking, Review, Promotion,
    SalonPhoto, Favorite, AdminAudit, SalonMember, SalonRole, OWNER_DEFAULT_PERMISSIONS,
    SalonModerationStatus, PhotoReport, PhotoReportStatus, MasterPhoto, ReviewPhoto,
    ClientLoyalty, SalonModel, ClientNote, ModelModerationStatus,
)
from app.models.sport import SportGymMember, SportOrganization
from app.core.security import get_password_hash
from app.web.auth import get_current_user_from_cookie

router = APIRouter()

# Роли, которые админ может назначать вручную. MASTER исключён —
# мастер создаётся через бизнес-флоу (профиль Master + привязка к салону).
# MODEL исключён — статус модели теперь аддитивный флаг User.is_model поверх
# обычной роли (см. app/api/v1/endpoints/model_matching.py), не отдельная role.
ASSIGNABLE_ROLES = {UserRole.CLIENT, UserRole.BUSINESS, UserRole.ADMIN}
CREATABLE_ROLES = {"client", "model", "master", "business", "sport_representative"}


def _temporary_password() -> str:
    groups = "abcdefghjkmnpqrstuvwxyz", "ABCDEFGHJKMNPQRSTUVWXYZ", "23456789"
    chars = [secrets.choice(group) for group in groups]
    chars.extend(secrets.choice("abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(13))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


# ── helpers ──────────────────────────────────────────────────────────────────
async def _get_admin(request: Request, db: AsyncSession):
    """Любой модератор (базовый или старший) — доступ к заявкам и жалобам на фото."""
    user = await get_current_user_from_cookie(request, db)
    if not user or not user.has_role(UserRole.ADMIN) or not user.is_active:
        return None
    return user


async def _get_business_order_operator(request: Request, db: AsyncSession):
    from app.core.config import settings

    actor = await _get_admin(request, db)
    if not actor or actor.id != settings.BUSINESS_ORDER_OPERATOR_ID:
        raise HTTPException(status_code=403, detail="Доступно ответственному за заказы.")
    return actor


async def _get_senior_admin(request: Request, db: AsyncSession):
    """Только старший модератор — пользователи, блокировка салонов, отзывы, аудит."""
    user = await _get_admin(request, db)
    if not user or not user.is_senior_admin:
        return None
    return user


def _audit(db, actor_id, action, target_type, target_id, detail, salon_id=None):
    """salon_id: заполняется для действий модератора над конкретным салоном
    (одобрение/отклонение заявки, блокировка, смена владельца, удаление,
    удаление отзыва/фото по жалобе) — иначе они не попадают в собственный
    лог владельца салона (staff.py фильтрует именно по salon_id). Для
    чисто платформенных действий (роли, блокировка пользователей и т.п.)
    остаётся None."""
    db.add(AdminAudit(
        actor_id=actor_id, action=action,
        target_type=target_type, target_id=target_id, detail=detail,
        salon_id=salon_id,
    ))


async def _active_admins_excluding(db, exclude_id) -> int:
    users = (await db.execute(select(User).where(User.is_active == True, User.id != exclude_id))).scalars().all()
    return sum(1 for u in users if u.has_role(UserRole.ADMIN))


async def _active_seniors_excluding(db, exclude_id) -> int:
    users = (await db.execute(select(User).where(User.is_active == True, User.is_senior_admin == True, User.id != exclude_id))).scalars().all()
    return sum(1 for u in users if u.has_role(UserRole.ADMIN))


def _back(tab: str, ok: str = "", err: str = "", extra: str = "") -> RedirectResponse:
    url = f"/admin?tab={tab}"
    if ok:
        url += f"&ok={quote(ok)}"
    if err:
        url += f"&err={quote(err)}"
    if extra:
        url += f"&{extra}"
    return RedirectResponse(url=url, status_code=302)


# ── ПОЛЬЗОВАТЕЛИ ─────────────────────────────────────────────────────────────
@router.post("/users/create")
async def create_user(
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(...),
    roles: List[str] = Form(default=[]),
    db: AsyncSession = Depends(get_db),
):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    from app.schemas.user import try_normalize_phone

    name = " ".join(full_name.split())
    normalized_phone = try_normalize_phone(phone)
    if not normalized_phone:
        return _back("users", err="Проверьте номер телефона")
    if len(name) > 100 or len(name.split()) < 2:
        return _back("users", err="Укажите фамилию и имя")

    selected = {role.strip() for role in roles if role.strip() in CREATABLE_ROLES}
    is_sport_representative = "sport_representative" in selected
    selected.discard("sport_representative")
    if is_sport_representative:
        selected.add("business")
    if not selected:
        return _back("users", err="Выберите хотя бы одну роль")
    if (await db.execute(select(User.id).where(User.phone == normalized_phone))).scalar_one_or_none():
        return _back("users", err="Аккаунт с таким телефоном уже существует")

    primary = next(role for role in ("business", "master", "model", "client") if role in selected)
    temporary_password = _temporary_password()
    user = User(
        phone=normalized_phone,
        full_name=name,
        hashed_password=get_password_hash(temporary_password),
        role=UserRole(primary),
        additional_roles=sorted(selected - {primary}),
        is_model="model" in selected,
        admin_onboarding_step="consent",
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return _back("users", err="Аккаунт с таким телефоном уже существует")

    roles_label = ", ".join(sorted(selected))
    _audit(
        db, admin.id, "create_user", "user", user.id,
        f"{normalized_phone}: роли → {roles_label}; требуется первичная настройка",
    )
    await db.commit()
    return HTMLResponse(
        content=f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Аккаунт создан — Руми</title>
<body style="font:16px system-ui;max-width:38rem;margin:10vh auto;padding:1.5rem">
    <h1>Аккаунт создан</h1>
    <p>Передайте временный пароль пользователю по безопасному каналу.
       При первом входе ему нужно будет принять документы и сменить пароль.</p>
    <p><strong>Телефон:</strong> {html.escape(normalized_phone)}</p>
    <p><strong>Временный пароль:</strong>
       <code>{html.escape(temporary_password)}</code></p>
    <p><a href="/admin?tab=users">Вернуться к пользователям</a></p>
</body></html>""",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post("/users/{uid}/role")
async def change_role(uid: int, request: Request, role: str = Form(...), db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not target:
        return _back("users", err="Пользователь не найден")
    try:
        new_role = UserRole(role)
    except ValueError:
        return _back("users", err="Недопустимая роль")
    if new_role not in ASSIGNABLE_ROLES:
        return _back("users", err="Эту роль нельзя назначить вручную")
    if target.id == admin.id:
        return _back("users", err="Нельзя менять собственную роль")
    if target.role == UserRole.ADMIN and new_role != UserRole.ADMIN and await _active_admins_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя разжаловать последнего администратора")
    if target.role == UserRole.ADMIN and target.is_senior_admin and new_role != UserRole.ADMIN and await _active_seniors_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя разжаловать последнего старшего модератора")

    old = target.role.value
    # Роль ушла с ADMIN — теряется и старшинство, чтобы не оставалось
    # мёртвого senior-флага на пользователе без прав модератора.
    if new_role != UserRole.ADMIN and "admin" not in (target.additional_roles or []):
        target.is_senior_admin = False
    target.role = new_role
    _audit(db, admin.id, "change_role", "user", target.id, f"{target.phone}: {old} → {new_role.value}")
    await db.commit()
    return _back("users", ok=f"Роль {target.phone}: {old} → {new_role.value}")


@router.post("/users/assign-roles")
async def assign_user_roles(
    request: Request,
    phone: str = Form(""),
    user_id: Optional[int] = Form(None),
    roles: List[str] = Form(default=[]),
    is_senior: Optional[str] = Form(None),
    return_tab: str = Form("overview"),
    db: AsyncSession = Depends(get_db),
):
    """Назначение нескольких ролей пользователю (например: модератор + владелец бизнеса)."""
    from app.schemas.user import try_normalize_phone

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = None
    if user_id:
        target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    elif phone:
        normalized = try_normalize_phone(phone)
        if normalized:
            target = (await db.execute(select(User).where(User.phone == normalized))).scalar_one_or_none()
        if not target:
            target = (await db.execute(select(User).where(User.phone == phone.strip()))).scalar_one_or_none()

    if not target:
        return _back(return_tab, err="Пользователь с указанным телефоном не найден")

    if target.id == admin.id:
        return _back(return_tab, err="Нельзя менять роли самому себе")

    allowed_roles = {"admin", "business", "master", "model", "client"}
    selected = [r.strip() for r in roles if r.strip() in allowed_roles]
    if not selected:
        selected = ["client"]

    has_admin_role = "admin" in selected
    senior_flag = bool(is_senior and str(is_senior).lower() in ("1", "true", "on"))

    # Защита от разжалования последнего администратора / старшего модератора
    if target.has_role(UserRole.ADMIN) and not has_admin_role and await _active_admins_excluding(db, target.id) == 0:
        return _back(return_tab, err="Нельзя разжаловать последнего администратора")
    if target.has_role(UserRole.ADMIN) and target.is_senior_admin and (not has_admin_role or not senior_flag) and await _active_seniors_excluding(db, target.id) == 0:
        return _back(return_tab, err="Нельзя разжаловать последнего старшего модератора")

    primary = "client"
    for r in ["admin", "business", "master", "model", "client"]:
        if r in selected:
            primary = r
            break

    target.role = UserRole(primary)
    target.additional_roles = [r for r in selected if r != primary]
    target.is_model = "model" in selected
    target.is_senior_admin = senior_flag if has_admin_role else False

    role_ru = {
        "admin": "Модератор",
        "business": "Бизнес",
        "master": "Мастер",
        "model": "Модель",
        "client": "Клиент",
    }
    roles_str = ", ".join(role_ru.get(r, r) for r in selected)
    if target.is_senior_admin:
        roles_str += " (старший)"

    _audit(db, admin.id, "assign_roles", "user", target.id, f"{target.phone}: роли → {roles_str}")
    await db.commit()

    return _back(return_tab, ok=f"Пользователю {target.phone} назначены роли: {roles_str}")


@router.post("/salons/{sid}/grant-trial")
async def grant_trial(sid: int, request: Request, days: int = Form(30),
                    db: AsyncSession = Depends(get_db)):
    """Выдать салону ручной бесплатный период.

    Для первого клиента и отдельных договорённостей можно выдавать не только
    стандартные 14 дней, но и любой произвольный срок (например, 30 дней).
    """
    from app.models.models import Salon, SalonSubscriptionStatus
    from app.services.subscription import start_trial

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")

    days = max(1, min(int(days or 30), 3650))
    active_masters = (await db.execute(
        select(func.count(Master.id)).where(
           Master.salon_id == salon.id, Master.is_active == True,  # noqa: E712
        )
    )).scalar() or 0
    salon.subscription_status = SalonSubscriptionStatus.TRIALING
    salon.trial_used_at = None  # снимаем отметку, чтобы start_trial проставил свежую
    ends = start_trial(salon, days, active_masters=active_masters)
    _audit(db, admin.id, "grant_trial", "salon", salon.id,
           f"«{salon.name}»: выдан пробный период {days} дн. до {ends:%d.%m.%Y}",
           salon_id=salon.id)
    await db.commit()
    return _back("salons", ok=f"«{salon.name}»: пробный период до {ends:%d.%m.%Y}")


@router.post("/subscription/extend-free")
async def extend_free_subscription(
    request: Request,
    target: str = Form(...),
    days: int = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """Добавить бесплатные дни выбранному салону или модели."""
    from app.models.models import Salon, User
    from app.services.subscription import SubscriptionError, extend_free_period

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    try:
        target_type, target_id_raw = target.split(":", 1)
        target_id = int(target_id_raw)
    except (ValueError, TypeError):
        return _back("salons", err="Некорректный получатель продления")

    if target_type == "salon":
        entity = (await db.execute(select(Salon).where(Salon.id == target_id))).scalar_one_or_none()
        display_name = f"салону «{entity.name}»" if entity else ""
        salon_id = target_id
    elif target_type == "model":
        entity = (await db.execute(select(User).where(User.id == target_id, User.is_model == True))).scalar_one_or_none()  # noqa: E712
        display_name = f"модели «{entity.full_name or entity.phone}»" if entity else ""
        salon_id = None
    else:
        entity = None
        display_name = ""
        salon_id = None

    if not entity:
        return _back("salons", err="Салон или модель не найдены")
    try:
        ends = extend_free_period(entity, days)
    except SubscriptionError as exc:
        return _back("salons", err=str(exc))

    _audit(
        db, admin.id, "extend_free_period", target_type, entity.id,
        f"{display_name}: добавлено бесплатных дней — {days}, "
        f"новый срок до {ends:%d.%m.%Y}",
        salon_id=salon_id,
    )
    await db.commit()
    return _back("salons", ok=f"{display_name}: бесплатный период до {ends:%d.%m.%Y}")



@router.post("/users/{uid}/grant-trial")
async def grant_user_trial(uid: int, request: Request, days: int = Form(30),
                         db: AsyncSession = Depends(get_db)):
    """Выдать модели ручной бесплатный период. Позволяет отдельно продлить
    подписку конкретной модели без привязки к стандартным 14 дням."""
    from app.models.models import SalonSubscriptionStatus
    from app.services.subscription import start_trial

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not target:
        return _back("users", err="Пользователь не найден")
    if not target.is_model:
        return _back("users", err="Пробный период выдаётся только модели")

    days = max(1, min(int(days or 30), 3650))
    target.subscription_status = SalonSubscriptionStatus.TRIALING
    target.trial_used_at = None
    ends = start_trial(target, days)
    _audit(db, admin.id, "grant_trial", "user", target.id,
           f"«{target.full_name or target.phone}»: выдан пробный период {days} дн. до {ends:%d.%m.%Y}")
    await db.commit()
    return _back("users", ok=f"«{target.full_name or target.phone}»: пробный период до {ends:%d.%m.%Y}")


@router.post("/salons/{sid}/grant-access")
async def grant_access(sid: int, request: Request, months: int = Form(1),
                       forever: str = Form(""),
                       db: AsyncSession = Depends(get_db)):
    """Выдать/продлить ПЛАТНЫЙ доступ руками — для оплат мимо кассы (счёт,
    наличные, договор). Продлеваем от текущего срока, если он ещё не истёк,
    иначе от сегодня.

    ``forever`` — доступ по договорённости без срока (кнопка «Бессрочно»).
    Месяцами его не выдать: форма ограничена 120, а такие салоны у нас носят
    дату 2099 года — та же, что у салонов, оставленных бесплатными при
    переходе на тарифы. Отдельной кнопкой, а не огромным числом в поле, чтобы
    в журнале было видно решение, а не описку.
    """
    from datetime import datetime, timedelta, timezone
    from app.models.models import Salon, SalonSubscriptionStatus
    from app.services.subscription import OPEN_ENDED_UNTIL, apply_successful_payment
    from app.services.tariffs import resolve_plan_for_employee_count

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")
    months = max(1, min(int(months or 1), 120))

    now = datetime.now(timezone.utc)
    current = salon.subscription_expires_at
    if current is not None and current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    base = current if current and current > now else now
    until = OPEN_ENDED_UNTIL if forever else base + timedelta(days=30 * months)

    active_masters = (await db.execute(
        select(func.count(Master.id)).where(
            Master.salon_id == salon.id, Master.is_active == True,  # noqa: E712
        )
    )).scalar() or 0
    if not salon.business_tier:
        plan = resolve_plan_for_employee_count(active_masters)
        salon.business_tier = plan if plan != "custom" else "corporate"

    apply_successful_payment(salon, until, active_masters=active_masters)
    salon.subscription_status = SalonSubscriptionStatus.ACTIVE
    how = "бессрочно (по договорённости)" if forever else f"на {months} мес."
    _audit(db, admin.id, "grant_access", "salon", salon.id,
           f"«{salon.name}»: доступ выдан вручную {how}, "
           f"до {salon.access_until:%d.%m.%Y}", salon_id=salon.id)
    await db.commit()
    ok = (f"«{salon.name}»: доступ открыт бессрочно" if forever
          else f"«{salon.name}»: доступ до {salon.access_until:%d.%m.%Y}")
    return _back("salons", ok=ok)


@router.post("/salons/{sid}/set-plan")
async def set_salon_plan(sid: int, request: Request, plan: str = Form(...),
                         db: AsyncSession = Depends(get_db)):
    """Сменить тариф салона руками — правило «понижение раз в 3 месяца» на
    админа не распространяется (например, после договорённости с продавцом)."""
    from app.models.models import Salon
    from app.services.tariffs import TARIFF_CATALOG

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")
    if plan not in TARIFF_CATALOG:
        return _back("salons", err="Неизвестный тариф")

    was = salon.business_tier or "—"
    salon.business_tier = plan
    _audit(db, admin.id, "set_plan", "salon", salon.id,
           f"«{salon.name}»: тариф {was} → {plan}", salon_id=salon.id)
    await db.commit()
    return _back("salons", ok=f"«{salon.name}»: тариф {TARIFF_CATALOG[plan].name}")


@router.post("/salons/{sid}/custom-offer")
async def set_salon_custom_offer(
    sid: int,
    request: Request,
    price: Optional[int] = Form(None),
    notes: str = Form(""),
    reset: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Закрепить индивидуальное предложение (тариф) за салоном.
    Переопределяет расчёт по стандартной сетке платформы.
    """
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")

    if reset == "1" or price is None:
        salon.custom_subscription_price = None
        salon.custom_subscription_notes = None
        _audit(db, admin.id, "reset_custom_offer", "salon", salon.id,
               f"«{salon.name}»: индивидуальное предложение сброшено", salon_id=salon.id)
        await db.commit()
        return _back("salons", ok=f"«{salon.name}»: возвращён стандартный расчёт тарифа")

    if price < 0:
        return _back("salons", err="Цена не может быть отрицательной")

    salon.custom_subscription_price = int(price)
    clean_notes = (notes or "").strip()
    salon.custom_subscription_notes = clean_notes or None
    _audit(db, admin.id, "set_custom_offer", "salon", salon.id,
           f"«{salon.name}»: закреплено индивидуальное предложение {price} ₽/мес ({clean_notes})",
           salon_id=salon.id)
    await db.commit()
    formatted = f"{price:,}".replace(",", " ")
    return _back("salons", ok=f"«{salon.name}»: закреплён индивидуальный тариф {formatted} ₽/мес")


@router.post("/salons/{sid}/revoke-access")
async def revoke_access(sid: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Снять доступ немедленно (нарушение, ошибочная выдача). Салон уходит из
    каталога и перестаёт принимать новую запись; созданные брони не трогаем."""
    from datetime import datetime, timezone
    from app.models.models import Salon, SalonSubscriptionStatus

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")

    now = datetime.now(timezone.utc)
    salon.access_until = now
    salon.subscription_expires_at = now
    salon.subscription_status = SalonSubscriptionStatus.CANCELED
    salon.auto_renew = False
    _audit(db, admin.id, "revoke_access", "salon", salon.id,
           f"«{salon.name}»: доступ снят вручную", salon_id=salon.id)
    await db.commit()
    return _back("salons", ok=f"«{salon.name}»: доступ снят, салон вне каталога")


@router.post("/users/{uid}/toggle-active")
async def toggle_active(uid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not target:
        return _back("users", err="Пользователь не найден")
    if target.id == admin.id:
        return _back("users", err="Нельзя заблокировать самого себя")
    if target.role == UserRole.ADMIN and target.is_active and await _active_admins_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя заблокировать последнего администратора")
    if target.role == UserRole.ADMIN and target.is_active and target.is_senior_admin and await _active_seniors_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя заблокировать последнего старшего модератора")

    target.is_active = not target.is_active
    state = "разблокирован" if target.is_active else "заблокирован"
    _audit(db, admin.id, "toggle_active", "user", target.id, f"{target.phone}: {state}")
    await db.commit()
    return _back("users", ok=f"{target.phone} {state}")


@router.post("/users/{uid}/toggle-senior")
async def toggle_senior(uid: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Назначить/снять статус старшего модератора — только среди пользователей с role=ADMIN."""
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not target:
        return _back("users", err="Пользователь не найден")
    if target.role != UserRole.ADMIN:
        return _back("users", err="Статус старшего модератора применим только к модераторам")
    if target.id == admin.id:
        return _back("users", err="Нельзя менять собственный статус старшинства")
    if target.is_senior_admin and await _active_seniors_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя снять последнего старшего модератора")

    target.is_senior_admin = not target.is_senior_admin
    state = "назначен старшим модератором" if target.is_senior_admin else "снят со старшего модератора"
    _audit(db, admin.id, "toggle_senior", "user", target.id, f"{target.phone}: {state}")
    await db.commit()
    return _back("users", ok=f"{target.phone} {state}")


@router.post("/users/{uid}/reset-password")
async def reset_password(uid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not target:
        return _back("users", err="Пользователь не найден")

    temp = secrets.token_urlsafe(9)
    target.hashed_password = get_password_hash(temp)
    _audit(db, admin.id, "reset_password", "user", target.id, f"{target.phone}: сброс пароля")
    await db.commit()
    # временный пароль показываем один раз
    return _back("users", ok=f"Пароль {target.phone} сброшен", extra=f"temp_pw={quote(temp)}&temp_for={quote(target.phone)}")


@router.post("/users/{uid}/delete")
async def delete_user(uid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    target = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not target:
        return _back("users", err="Пользователь не найден")
    if target.id == admin.id:
        return _back("users", err="Нельзя удалить самого себя")
    if target.role == UserRole.ADMIN and await _active_admins_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя удалить последнего администратора")
    if target.role == UserRole.ADMIN and target.is_senior_admin and await _active_seniors_excluding(db, target.id) == 0:
        return _back("users", err="Нельзя удалить последнего старшего модератора")

    # Сложные связи блокируем — их надо разрулить явно (заблокируйте пользователя).
    # Персонал (SalonMember) держит created_by-ссылки в аудите склада/зарплат/
    # закрытий/движений лояльности (не nullable) — их массово чистить нельзя,
    # это исказит записи салона; такого пользователя удаляем через салон.
    owns_salon = (await db.execute(select(func.count(Salon.id)).where(Salon.creator_id == target.id))).scalar() or 0
    is_master = (await db.execute(select(func.count(Master.id)).where(Master.user_id == target.id))).scalar() or 0
    # Блокируем ТОЛЬКО активное членство (текущий сотрудник). Неактивные
    # (снятый владелец/уволенный сотрудник — remove_member делает soft-delete)
    # не должны мешать удалению: их строки чистим ниже.
    is_staff = (await db.execute(select(func.count(SalonMember.id)).where(
        SalonMember.user_id == target.id, SalonMember.is_active == True
    ))).scalar() or 0
    if owns_salon:
        return _back("users", err="Пользователь владеет салоном — сначала переназначьте владельца")
    if is_master:
        return _back("users", err="У пользователя есть профиль мастера — удалите его через салон")
    if is_staff:
        return _back("users", err="Пользователь — активный сотрудник салона; сначала удалите его из салона (или заблокируйте)")

    phone = target.phone
    # Чистим клиентские зависимости. ClientLoyalty каскадит движения баллов
    # (ondelete=CASCADE). Review.staff_user_id — SET NULL на уровне БД.
    await db.execute(delete(Favorite).where(Favorite.user_id == target.id))
    await db.execute(delete(Review).where(Review.client_id == target.id))
    await db.execute(delete(Booking).where(Booking.client_id == target.id))
    await db.execute(delete(ClientLoyalty).where(ClientLoyalty.client_id == target.id))
    await db.execute(delete(SalonModel).where(SalonModel.user_id == target.id))
    await db.execute(delete(ClientNote).where(
        (ClientNote.client_id == target.id) | (ClientNote.author_id == target.id)
    ))
    await db.execute(delete(PhotoReport).where(PhotoReport.reporter_id == target.id))
    # Неактивные членства (активных нет — заблокированы выше) удаляем; ссылки
    # invited_by на удаляемого обнуляем, иначе FK не даст удалить юзера.
    await db.execute(update(SalonMember).where(SalonMember.invited_by_id == target.id).values(invited_by_id=None))
    await db.execute(delete(SalonMember).where(SalonMember.user_id == target.id))
    await db.delete(target)
    _audit(db, admin.id, "delete_user", "user", uid, f"удалён {phone}")
    try:
        await db.commit()
    except IntegrityError:
        # Остались непредвиденные связанные записи — не роняем 500, просим блокировку
        await db.rollback()
        return _back("users", err="У пользователя остались связанные данные — заблокируйте его вместо удаления")
    return _back("users", ok=f"Пользователь {phone} удалён")


async def _notify_owner_moderation(db, salon, approved: bool):
    """Уведомить владельца салона о решении по заявке (TG + email через ARQ)."""
    if not salon.creator_id:
        return
    owner = (await db.execute(select(User).where(User.id == salon.creator_id))).scalar_one_or_none()
    if not owner:
        return
    if approved:
        # Одобрение больше НЕ выводит салон в каталог само по себе — владелец
        # публикует его вручную кнопкой в шапке панели (см. Salon.published_at).
        tg = (f"✅ Салон «{salon.name}» прошёл модерацию! Откройте панель и нажмите "
              "«Опубликовать салон», чтобы он появился в каталоге и открылась запись.")
        subj = "Салон прошёл модерацию — Руми"
        body = (f"Салон «{salon.name}» прошёл модерацию. Осталось опубликовать его: "
                "откройте бизнес-панель и нажмите «Опубликовать салон» — после этого "
                "он появится в каталоге и клиенты смогут записываться.")
    else:
        why = f"\nПричина: {salon.rejection_reason}" if salon.rejection_reason else ""
        tg = f"⚠️ Заявка по салону «{salon.name}» отклонена.{why}"
        subj = "Заявка отклонена — Руми"
        body = f"Заявка по салону «{salon.name}» отклонена.{why}"
    try:
        from app.core.worker import get_arq_pool
        pool = await get_arq_pool()
        # Сломанный Telegram пропускаем: письмо и так уходит, а отказ
        # переслал бы то же самое на почту второй раз.
        if owner.tg_chat_id and not owner.tg_broken_at:
            await pool.enqueue_job("send_tg_message", owner.tg_chat_id, tg)
        if owner.email:
            await pool.enqueue_job("send_email", owner.email, subj, body)
    except Exception:
        logger.exception("не удалось уведомить владельца о модерации salon=%s", salon.id)


# ── ЖАЛОБЫ НА ФОТО ───────────────────────────────────────────────────────────
@router.post("/reports/{rid}/resolve")
async def report_resolve(rid: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Жалоба обоснована: удаляем фото, жалобу закрываем."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    from app.api.v1.endpoints.reports import _photo_and_salon_id
    from app.services.uploads import delete_stored

    report = (await db.execute(select(PhotoReport).where(PhotoReport.id == rid))).scalar_one_or_none()
    if not report or report.status != PhotoReportStatus.PENDING:
        return _back("reports", err="Жалоба не найдена или уже обработана")
    url, _sid = await _photo_and_salon_id(db, report)
    if report.master_photo_id:
        photo = (await db.execute(select(MasterPhoto).where(MasterPhoto.id == report.master_photo_id))).scalar_one_or_none()
    else:
        photo = (await db.execute(select(ReviewPhoto).where(ReviewPhoto.id == report.review_photo_id))).scalar_one_or_none()
    if photo:
        await db.delete(photo)
    report.status = PhotoReportStatus.RESOLVED
    report.resolved_by_id = admin.id
    report.resolved_at = datetime.now(timezone.utc)
    _audit(db, admin.id, "report_resolve", "photo_report", rid, "фото удалено", salon_id=_sid)
    await db.commit()
    if url and url.startswith("/uploads/"):
        delete_stored(url)
    return _back("reports", ok="Фото удалено, жалоба закрыта")


@router.post("/reports/{rid}/dismiss")
async def report_dismiss(rid: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Жалоба необоснована: фото остаётся, жалобу закрываем."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    from app.api.v1.endpoints.reports import _photo_and_salon_id

    report = (await db.execute(select(PhotoReport).where(PhotoReport.id == rid))).scalar_one_or_none()
    if not report or report.status != PhotoReportStatus.PENDING:
        return _back("reports", err="Жалоба не найдена или уже обработана")
    _, sid = await _photo_and_salon_id(db, report)
    report.status = PhotoReportStatus.DISMISSED
    report.resolved_by_id = admin.id
    report.resolved_at = datetime.now(timezone.utc)
    _audit(db, admin.id, "report_dismiss", "photo_report", rid, "оставлено", salon_id=sid)
    await db.commit()
    return _back("reports", ok="Жалоба отклонена, фото оставлено")


# ── ОБРАЩЕНИЯ ────────────────────────────────────────────────────────────────
@router.post("/support/{sid}/answer")
async def support_answer(sid: int, request: Request, answer: str = Form(""),
                         db: AsyncSession = Depends(get_db)):
    """Ответить на обращение из бота — доступно любому модератору.

    Разбор обращений это дежурная работа, а не привилегия старшего: запирать
    её значило бы копить непрочитанное, пока старший в отпуске.
    """
    from app.models.models import SupportRequest
    from app.services.support import send_answer

    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    text = answer.strip()
    if not text:
        return _back("support", err="Пустой ответ не отправляем")

    req = (await db.execute(
        select(SupportRequest).where(SupportRequest.id == sid)
    )).scalar_one_or_none()
    if req is None:
        return _back("support", err="Обращение не найдено")
    if req.answer:
        return _back("support", err=f"На обращение №{sid} уже отвечали")

    delivered = await send_answer(db, req, text, admin)
    _audit(db, admin.id, "support_answer", "support_request", sid, text[:200])
    await db.commit()

    if not delivered:
        return _back("support", err=f"№{sid}: ответ сохранён, но доставить не удалось")
    return _back("support", ok=f"Ответ на обращение №{sid} отправлен")


# ── САЛОНЫ ───────────────────────────────────────────────────────────────────
@router.post("/sport/organizations/{organization_id}/owner")
async def sport_organization_owner(
    organization_id: int,
    request: Request,
    owner_phone: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    organization = await db.scalar(
        select(SportOrganization)
        .where(SportOrganization.id == organization_id)
        .with_for_update()
    )
    if organization is None:
        return _back("sport", err="Спортивный клуб не найден")

    from app.schemas.user import try_normalize_phone

    owner_phone = owner_phone.strip()
    memberships = (await db.execute(
        select(SportGymMember).where(
            SportGymMember.organization_id == organization.id
        ).with_for_update()
    )).scalars().all()
    for membership in memberships:
        membership.is_creator = False
        if membership.role == "owner":
            membership.is_active = False

    if not owner_phone:
        organization.creator_id = None
        _audit(
            db, admin.id, "sport_organization_owner", "sport_organization",
            organization.id, f"{organization.name}: владелец снят",
        )
        await db.commit()
        return _back("sport", ok=f"«{organization.name}»: владелец снят")

    normalized_phone = try_normalize_phone(owner_phone)
    if normalized_phone is None:
        await db.rollback()
        return _back("sport", err="Проверьте номер телефона владельца")
    owner = await db.scalar(select(User).where(User.phone == normalized_phone))
    if owner is None:
        await db.rollback()
        return _back("sport", err="Пользователь с таким телефоном не найден")

    membership = next(
        (item for item in memberships if item.user_id == owner.id),
        None,
    )
    if membership is None:
        membership = SportGymMember(
            organization_id=organization.id,
            user_id=owner.id,
            role="owner",
            is_creator=True,
            is_active=True,
        )
        db.add(membership)
    else:
        membership.role = "owner"
        membership.is_creator = True
        membership.is_active = True

    organization.creator_id = owner.id
    if owner.role != UserRole.ADMIN:
        owner.role = UserRole.BUSINESS
    _audit(
        db,
        admin.id,
        "sport_organization_owner",
        "sport_organization",
        organization.id,
        f"{organization.name}: владелец → {normalized_phone}",
    )
    await db.commit()
    return _back("sport", ok=f"«{organization.name}»: владелец → {normalized_phone}")


@router.post("/sport/organizations/{organization_id}/add-owner")
async def sport_organization_add_owner(
    organization_id: int,
    request: Request,
    owner_phone: str = Form(""),
    owner_name: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Назначить совладельца спортивного клуба (доступно любому модератору)."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    organization = await db.scalar(
        select(SportOrganization).where(SportOrganization.id == organization_id)
    )
    if not organization:
        return _back("sport", err="Спортивный клуб не найден")

    from app.models.sport import SPORT_OWNER_PERMISSIONS
    from app.schemas.user import try_normalize_phone

    owner_phone = owner_phone.strip()
    if not owner_phone:
        return _back("sport", err="Укажите номер телефона владельца")

    normalized_phone = try_normalize_phone(owner_phone)
    if normalized_phone is None:
        return _back("sport", err="Проверьте номер телефона владельца")

    owner = await db.scalar(select(User).where(User.phone == normalized_phone))
    if owner is None:
        import secrets
        from app.core.security import get_password_hash
        display_name = (owner_name or "").strip() or "Владелец"
        owner = User(
            phone=normalized_phone,
            full_name=display_name,
            hashed_password=get_password_hash(secrets.token_urlsafe(12)),
            role=UserRole.BUSINESS,
            is_active=True,
            is_guest=False,
        )
        db.add(owner)
        await db.flush()

    membership = await db.scalar(
        select(SportGymMember).where(
            SportGymMember.organization_id == organization.id,
            SportGymMember.user_id == owner.id,
        ).with_for_update()
    )

    is_first = organization.creator_id is None
    if membership is None:
        membership = SportGymMember(
            organization_id=organization.id,
            user_id=owner.id,
            role="owner",
            permissions=dict(SPORT_OWNER_PERMISSIONS),
            is_creator=is_first,
            is_active=True,
        )
        db.add(membership)
    else:
        membership.role = "owner"
        membership.permissions = dict(SPORT_OWNER_PERMISSIONS)
        membership.is_active = True
        if is_first:
            membership.is_creator = True

    if is_first:
        organization.creator_id = owner.id
    if owner.role != UserRole.ADMIN:
        owner.role = UserRole.BUSINESS

    _audit(
        db, admin.id, "sport_organization_add_owner", "sport_organization",
        organization.id, f"{organization.name}: добавлен владелец → {normalized_phone}",
    )
    await db.commit()
    return _back("sport", ok=f"«{organization.name}»: добавлен владелец → {normalized_phone}")


@router.post("/sport/organizations/{organization_id}/remove-owner")
async def sport_organization_remove_owner(
    organization_id: int,
    request: Request,
    user_id: int = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """Снять владельца спортивного клуба (доступно любому модератору)."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    organization = await db.scalar(
        select(SportOrganization).where(SportOrganization.id == organization_id)
    )
    if not organization:
        return _back("sport", err="Спортивный клуб не найден")

    membership = await db.scalar(
        select(SportGymMember).where(
            SportGymMember.organization_id == organization.id,
            SportGymMember.user_id == user_id,
            SportGymMember.is_active.is_(True),
        ).with_for_update()
    )
    if not membership:
        return _back("sport", err="Владелец не найден")

    membership.is_active = False
    if membership.is_creator:
        membership.is_creator = False
        organization.creator_id = None
        other = await db.scalar(
            select(SportGymMember).where(
                SportGymMember.organization_id == organization.id,
                SportGymMember.user_id != user_id,
                SportGymMember.role == "owner",
                SportGymMember.is_active.is_(True),
            )
        )
        if other:
            other.is_creator = True
            organization.creator_id = other.user_id

    _audit(
        db, admin.id, "sport_organization_remove_owner", "sport_organization",
        organization.id, f"{organization.name}: снят владелец id={user_id}",
    )
    await db.commit()
    return _back("sport", ok=f"«{organization.name}»: владелец снят")


@router.post("/sport/orders/{request_id}/confirm")
async def confirm_sport_order(request_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    from pydantic import ValidationError
    from app.services.sport_orders import ConfirmedSportOrder, activate_sport_order

    actor = await _get_business_order_operator(request, db)
    form = await request.form()
    fields = dict(form)
    fields["application_id"] = request_id
    fields["offer_confirmed"] = form.get("offer_confirmed") == "1"
    fields["order_confirmed"] = form.get("order_confirmed") == "1"
    for name in ("functions", "key_functions"):
        fields[name] = [item.strip() for item in str(form.get(name, "")).splitlines() if item.strip()]
    if not fields.get("organization_id"):
        fields.pop("organization_id", None)
    if fields.get("processing") == "not_applicable":
        fields.pop("processing_version", None)
    try:
        order = ConfirmedSportOrder.model_validate(fields)
        org_id = await activate_sport_order(db, order, actor_id=actor.id)
        await db.commit()
    except ValidationError as exc:
        names = ", ".join(".".join(map(str, err["loc"])) or "срок, редакции и поручение"
                          for err in exc.errors(include_input=False))
        return _back("applications", err=f"Проверьте поля заказа: {names}.")
    except ValueError as exc:
        return _back("applications", err=str(exc))
    return _back("applications", ok=f"Заказ подтверждён. Кабинет клуба № {org_id}.")


@router.post("/business/renewal/{action}")
async def record_business_renewal(action: str, request: Request, db: AsyncSession = Depends(get_db)):
    from pydantic import ValidationError
    from app.services.business_renewals import LegacyRenewalTerms, PriceNotice, confirm_legacy_renewal, record_price_notice

    actor = await _get_business_order_operator(request, db)
    form = await request.form()
    try:
        if action == "confirm":
            data = LegacyRenewalTerms.model_validate(dict(form))
        elif action == "notice":
            data = PriceNotice.model_validate(dict(form))
        else:
            raise HTTPException(status_code=404, detail="Операция не найдена.")
        salon = await db.get(Salon, data.salon_id, with_for_update=True)
        if not salon:
            raise ValueError("Салон не найден.")
        if action == "confirm":
            confirm_legacy_renewal(salon, data, actor.id)
        else:
            await record_price_notice(db, salon, data, actor.id)
        await db.commit()
    except ValidationError as exc:
        names = ", ".join(str(err["loc"][0]) for err in exc.errors(include_input=False))
        return _back("support", err=f"Проверьте поля: {names}.")
    except ValueError as exc:
        return _back("support", err=str(exc))
    except IntegrityError:
        return _back("support", err="Запись с таким подтверждением или датой уже сохранена.")
    return _back("support", ok=f"Условия автопродления салона № {data.salon_id} сохранены.")


@router.post("/business/downtime-compensations")
async def record_business_downtime_compensation(request: Request, db: AsyncSession = Depends(get_db)):
    from pydantic import ValidationError

    from app.services.downtime_compensation import SettledDowntimeCompensation, record_downtime_compensation

    actor = await _get_business_order_operator(request, db)
    form = await request.form()
    try:
        data = SettledDowntimeCompensation.model_validate(dict(form))
        record_id = await record_downtime_compensation(db, data, actor.id)
        await db.commit()
    except ValidationError as exc:
        names = ", ".join(str(err["loc"][0]) for err in exc.errors(include_input=False))
        return _back("support", err=f"Проверьте поля: {names}.")
    except ValueError as exc:
        return _back("support", err=str(exc))
    except IntegrityError:
        return _back("support", err="Компенсация с таким подтверждением уже учтена.")
    return _back("support", ok=f"Компенсация простоя № {record_id} учтена.")


@router.post("/sport/organizations/{organization_id}/approve")
async def sport_organization_approve(
    organization_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    organization = (
        await db.execute(
            select(SportOrganization).where(SportOrganization.id == organization_id)
        )
    ).scalar_one_or_none()
    if organization is None:
        return _back("applications", err="Спортивный клуб не найден")
    organization.moderation_status = "approved"
    organization.rejection_reason = None
    organization.is_published = True
    _audit(
        db,
        admin.id,
        "sport_organization_approve",
        "sport_organization",
        organization_id,
        organization.name,
    )
    await db.commit()
    return _back("applications", ok=f"«{organization.name}» одобрен")


@router.post("/sport/organizations/{organization_id}/reject")
async def sport_organization_reject(
    organization_id: int,
    request: Request,
    reason: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    organization = (
        await db.execute(
            select(SportOrganization).where(SportOrganization.id == organization_id)
        )
    ).scalar_one_or_none()
    if organization is None:
        return _back("applications", err="Спортивный клуб не найден")
    organization.moderation_status = "rejected"
    organization.rejection_reason = reason.strip() or None
    organization.is_published = False
    _audit(
        db,
        admin.id,
        "sport_organization_reject",
        "sport_organization",
        organization_id,
        f"{organization.name}: {reason.strip()[:200]}",
    )
    await db.commit()
    return _back("applications", ok=f"«{organization.name}» отклонён")


@router.post("/sport/organizations/{organization_id}/custom-offer")
async def sport_organization_custom_offer(
    organization_id: int,
    request: Request,
    price: Optional[int] = Form(None),
    notes: str = Form(""),
    reset: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Закрепить индивидуальное предложение (тариф) за спортивным клубом."""
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    from app.models.sport import SportOrganization

    org = (await db.execute(select(SportOrganization).where(SportOrganization.id == organization_id))).scalar_one_or_none()
    if not org:
        return _back("sport", err="Спортивный клуб не найден")

    if reset == "1" or price is None:
        org.custom_subscription_price = None
        org.custom_subscription_notes = None
        _audit(db, admin.id, "reset_custom_offer", "sport_organization", org.id,
               f"«{org.name}»: индивидуальное предложение сброшено")
        await db.commit()
        return _back("sport", ok=f"«{org.name}»: возвращён стандартный расчёт тарифа")

    if price < 0:
        return _back("sport", err="Цена не может быть отрицательной")

    org.custom_subscription_price = int(price)
    clean_notes = (notes or "").strip()
    org.custom_subscription_notes = clean_notes or None
    _audit(db, admin.id, "set_custom_offer", "sport_organization", org.id,
           f"«{org.name}»: закреплено индивидуальное предложение {price} ₽/мес ({clean_notes})")
    await db.commit()
    formatted = f"{price:,}".replace(",", " ")
    return _back("sport", ok=f"«{org.name}»: закреплён индивидуальный тариф {formatted} ₽/мес")


@router.post("/sport/organizations/{organization_id}/grant-trial")
async def sport_organization_grant_trial(
    organization_id: int,
    request: Request,
    days: int = Form(30),
    db: AsyncSession = Depends(get_db),
):
    """Выдать спортивному клубу бесплатный пробный период."""
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    from app.models.sport import SportOrganization
    from datetime import datetime, timedelta, timezone

    org = (await db.execute(select(SportOrganization).where(SportOrganization.id == organization_id))).scalar_one_or_none()
    if not org:
        return _back("sport", err="Спортивный клуб не найден")

    days = max(1, min(int(days or 30), 3650))
    org.subscription_status = "trialing"
    now = datetime.now(timezone.utc)
    base = org.subscription_expires_at if org.subscription_expires_at and org.subscription_expires_at > now else now
    org.subscription_expires_at = base + timedelta(days=days)
    _audit(db, admin.id, "sport_grant_trial", "sport_organization", org.id,
           f"«{org.name}»: выдан бесплатный период {days} дн. до {org.subscription_expires_at:%d.%m.%Y}")
    await db.commit()
    return _back("sport", ok=f"«{org.name}»: пробный период продлён до {org.subscription_expires_at:%d.%m.%Y}")


@router.post("/sport/organizations/{organization_id}/grant-access")
async def sport_organization_grant_access(
    organization_id: int,
    request: Request,
    months: int = Form(1),
    forever: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """Выдать спортивному клубу оплаченный доступ вручную."""
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    from app.models.sport import SportOrganization
    from app.services.subscription import OPEN_ENDED_UNTIL
    from datetime import datetime, timedelta, timezone

    org = (await db.execute(select(SportOrganization).where(SportOrganization.id == organization_id))).scalar_one_or_none()
    if not org:
        return _back("sport", err="Спортивный клуб не найден")

    now = datetime.now(timezone.utc)
    months = max(1, min(int(months or 1), 120))
    base = org.subscription_expires_at if org.subscription_expires_at and org.subscription_expires_at > now else now
    until = OPEN_ENDED_UNTIL if forever else base + timedelta(days=30 * months)
    org.subscription_status = "active"
    org.subscription_expires_at = until

    how = "бессрочно" if forever else f"на {months} мес."
    _audit(db, admin.id, "sport_grant_access", "sport_organization", org.id,
           f"«{org.name}»: доступ выдан {how} до {until:%d.%m.%Y}")
    await db.commit()
    ok = f"«{org.name}»: доступ открыт бессрочно" if forever else f"«{org.name}»: доступ открыт до {until:%d.%m.%Y}"
    return _back("sport", ok=ok)


@router.post("/salons/{sid}/approve")
async def salon_approve(sid: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Одобрить заявку салона: договор подтверждён → салон работает."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("applications", err="Салон не найден")
    salon.moderation_status = SalonModerationStatus.APPROVED
    salon.rejection_reason = None
    salon.is_active = True
    _audit(db, admin.id, "salon_approve", "salon", sid, salon.name, salon_id=sid)
    await db.commit()
    await _notify_owner_moderation(db, salon, approved=True)
    return _back("applications", ok=f"«{salon.name}» одобрен")


@router.post("/salons/{sid}/reject")
async def salon_reject(sid: int, request: Request, reason: str = Form(""), db: AsyncSession = Depends(get_db)):
    """Отклонить заявку салона (с причиной)."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("applications", err="Салон не найден")
    salon.moderation_status = SalonModerationStatus.REJECTED
    salon.rejection_reason = reason.strip() or None
    salon.is_active = False
    _audit(db, admin.id, "salon_reject", "salon", sid, f"{salon.name}: {reason.strip()[:200]}", salon_id=sid)
    await db.commit()
    await _notify_owner_moderation(db, salon, approved=False)
    return _back("applications", ok=f"«{salon.name}» отклонён")


@router.post("/salons/{sid}/toggle-active")
async def salon_toggle(sid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")
    salon.is_active = not salon.is_active
    state = "активирован" if salon.is_active else "деактивирован"
    _audit(db, admin.id, "salon_toggle", "salon", sid, f"{salon.name}: {state}", salon_id=sid)
    await db.commit()
    return _back("salons", ok=f"«{salon.name}» {state}")


@router.post("/salons/{sid}/contest-winner")
async def salon_contest_winner(sid: int, request: Request, months: int = Form(3),
                               db: AsyncSession = Depends(get_db)):
    """Отметить салон победителем конкурса (или снять отметку при months=0).

    Подъём в каталоге и метка живут до contest_winner_until. Срок конечный
    намеренно: приз на 3 месяца, а не навсегда (docs/decisions/0006).
    """
    from datetime import datetime, timedelta, timezone

    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")
    if months <= 0:
        salon.contest_winner_until = None
        detail = f"{salon.name}: отметка победителя снята"
        message = f"«{salon.name}»: отметка снята"
    else:
        months = min(months, 12)
        salon.contest_winner_until = datetime.now(timezone.utc) + timedelta(days=30 * months)
        detail = f"{salon.name}: победитель конкурса на {months} мес."
        message = f"«{salon.name}» — победитель конкурса на {months} мес."
    _audit(db, admin.id, "contest_winner", "salon", sid, detail, salon_id=sid)
    await db.commit()
    return _back("salons", ok=message)


@router.post("/salons/{sid}/restore")
async def salon_restore(sid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")
    salon.is_deleted = False
    salon.is_active = True
    _audit(db, admin.id, "salon_restore", "salon", sid, f"{salon.name}: восстановлен", salon_id=sid)
    await db.commit()
    return _back("salons", ok=f"«{salon.name}» восстановлен")


@router.post("/salons/{sid}/owner")
async def salon_owner(sid: int, request: Request, owner_phone: str = Form(""), db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")

    owner_phone = owner_phone.strip()

    # Снимаем is_creator с текущего создателя (если есть) в любом случае —
    # либо совсем снимаем владельца, либо передаём создателя другому.
    current_creator_membership = (await db.execute(
        select(SalonMember).where(SalonMember.salon_id == sid, SalonMember.is_creator == True)
    )).scalar_one_or_none()
    if current_creator_membership is not None:
        current_creator_membership.is_creator = False

    if not owner_phone:  # снять владельца
        # Ex-владелец теряет доступ: снятия is_creator мало — доступ даёт
        # активное членство + permissions, а не флаг создателя.
        if current_creator_membership is not None:
            current_creator_membership.is_active = False
        salon.creator_id = None
        _audit(db, admin.id, "salon_owner", "salon", sid, f"{salon.name}: владелец снят", salon_id=sid)
        await db.commit()
        return _back("salons", ok=f"«{salon.name}»: владелец снят")

    owner = (await db.execute(select(User).where(User.phone == owner_phone))).scalar_one_or_none()
    if not owner:
        return _back("salons", err="Пользователь с таким телефоном не найден")

    # Старый владелец (если это ДРУГОЙ человек) теряет доступ к салону —
    # иначе он сохранял бы OWNER-права: снятия is_creator недостаточно,
    # права даёт активное членство + permissions.
    if (
        current_creator_membership is not None
        and current_creator_membership.user_id != owner.id
    ):
        current_creator_membership.is_active = False

    # Множественные салоны на владельца разрешены — блокировки больше нет.
    membership = (await db.execute(
        select(SalonMember).where(SalonMember.salon_id == sid, SalonMember.user_id == owner.id)
    )).scalar_one_or_none()
    if membership is None:
        membership = SalonMember(
            salon_id=sid, user_id=owner.id, role=SalonRole.OWNER,
            is_creator=True, permissions=dict(OWNER_DEFAULT_PERMISSIONS), is_active=True,
        )
        db.add(membership)
    else:
        membership.role = SalonRole.OWNER
        membership.is_creator = True
        membership.is_active = True

    salon.creator_id = owner.id
    if owner.role != UserRole.ADMIN:
        owner.role = UserRole.BUSINESS  # владелец салона → бизнес-роль (для навигации/UX)
    _audit(db, admin.id, "salon_owner", "salon", sid, f"{salon.name}: владелец → {owner.phone}", salon_id=sid)
    await db.commit()
    return _back("salons", ok=f"«{salon.name}»: владелец → {owner.phone}")


@router.post("/salons/{sid}/delete")
async def salon_delete(sid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == sid))).scalar_one_or_none()
    if not salon:
        return _back("salons", err="Салон не найден")

    name = salon.name
    salon.is_deleted = True
    salon.is_active = False
    _audit(db, admin.id, "salon_delete", "salon", sid, f"удалён «{name}»", salon_id=sid)
    await db.commit()
    return _back("salons", ok=f"Салон «{name}» удалён")


# ── ОТЗЫВЫ ───────────────────────────────────────────────────────────────────
@router.post("/reviews/{rid}/delete")
async def review_delete(rid: int, request: Request, db: AsyncSession = Depends(get_db)):
    admin = await _get_senior_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)

    review = (await db.execute(select(Review).where(Review.id == rid))).scalar_one_or_none()
    if not review:
        return _back("reviews", err="Отзыв не найден")

    master_id, salon_id = review.master_id, review.salon_id
    await db.delete(review)
    await db.flush()

    # пересчёт рейтинга мастера (только по подтверждённым — как в ReviewService)
    master = (await db.execute(select(Master).where(Master.id == master_id))).scalar_one_or_none()
    if master:
        avg = (await db.execute(
            select(func.avg(Review.rating)).where(Review.master_id == master_id, Review.is_verified == True)
        )).scalar()
        master.rating = round(float(avg or 0.0), 1)
    # пересчёт рейтинга и счётчика салона (только по подтверждённым)
    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon:
        cnt = (await db.execute(
            select(func.count(Review.id)).where(Review.salon_id == salon_id, Review.is_verified == True)
        )).scalar() or 0
        avg = (await db.execute(
            select(func.avg(Review.rating)).where(Review.salon_id == salon_id, Review.is_verified == True)
        )).scalar()
        salon.reviews_count = cnt
        salon.rating = round(float(avg or 0.0), 1)

    _audit(db, admin.id, "review_delete", "review", rid, f"удалён отзыв #{rid}", salon_id=salon_id)
    await db.commit()
    return _back("reviews", ok="Отзыв удалён, рейтинг пересчитан")


# ── МОДЕЛИ (модерация анкет) ─────────────────────────────────────────────────
async def _notify_model_moderation(db, model_user: User, approved: bool):
    """Уведомить модель о решении по анкете (TG через ARQ) — по образцу
    _notify_owner_moderation для салонов."""
    if not model_user.tg_chat_id:
        return
    if approved:
        tg = "✅ Ваша анкета модели одобрена — теперь салоны видят вас в поиске."
    else:
        why = f"\nПричина: {model_user.model_rejection_reason}" if model_user.model_rejection_reason else ""
        tg = f"⚠️ Анкета модели отклонена.{why}"
    try:
        from app.core.worker import get_arq_pool
        pool = await get_arq_pool()
        await pool.enqueue_job("send_tg_message", model_user.tg_chat_id, tg)
    except Exception:
        logger.exception("не удалось уведомить модель о модерации user=%s", model_user.id)


@router.post("/models/{uid}/approve")
async def model_approve(uid: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Одобрить анкету модели: становится видна салонам в кандидатах."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    target = (await db.execute(select(User).where(User.id == uid, User.is_model == True))).scalar_one_or_none()
    if not target:
        return _back("applications", err="Анкета не найдена")
    target.model_moderation_status = ModelModerationStatus.APPROVED
    target.model_rejection_reason = None
    _audit(db, admin.id, "model_approve", "user", uid, target.full_name or target.phone)
    await db.commit()
    await _notify_model_moderation(db, target, approved=True)
    return _back("applications", ok=f"Анкета «{target.full_name or target.phone}» одобрена")


@router.post("/models/{uid}/reject")
async def model_reject(uid: int, request: Request, reason: str = Form(""), db: AsyncSession = Depends(get_db)):
    """Отклонить анкету модели (с причиной)."""
    admin = await _get_admin(request, db)
    if not admin:
        return RedirectResponse("/login?redirect=/admin", status_code=302)
    target = (await db.execute(select(User).where(User.id == uid, User.is_model == True))).scalar_one_or_none()
    if not target:
        return _back("applications", err="Анкета не найдена")
    target.model_moderation_status = ModelModerationStatus.REJECTED
    target.model_rejection_reason = reason.strip() or None
    _audit(db, admin.id, "model_reject", "user", uid, f"{target.full_name or target.phone}: {reason.strip()[:200]}")
    await db.commit()
    await _notify_model_moderation(db, target, approved=False)
    return _back("applications", ok=f"Анкета «{target.full_name or target.phone}» отклонена")
