# app/api/v1/endpoints/business.py
from datetime import date, datetime, timezone
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Form, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from typing import List
from fastapi.responses import HTMLResponse

from app.db.session import get_db
from app.models.models import (
    User, Salon, SalonPhoto, Master, Service, Promotion,
    SalonMember, SalonRole, OWNER_DEFAULT_PERMISSIONS, AdminAudit, ClientNote,
    SalonModel, UserRole, SalonModerationStatus, SalonSubscriptionStatus, SalonEveningDeal, ConsentDocument,
    SalonPanelMode,
)
from app.schemas.business import (
    SalonUpdateRequest,
    SalonResponse,
    MasterResponse,
    ServiceResponse,
    PromotionResponse
)
from app.api.deps import (
    get_current_user, check_salon_permission, get_user_primary_salon_id, get_salon_membership,
)
from app.services.analytics_service import AnalyticsService
from app.services.consent_service import add_consents
from app.web.pages.legal import BUSINESS_OFFER_VERSION, LEGAL_VERSION, PROCESSING_TERMS_VERSION
from app.services.subscription import has_access, needs_booking_agreement
from app.services import panel_sections
from app.core.config import settings
from app.core.limiter import limiter


async def ensure_owner_master(
    db: AsyncSession, salon_id: int, user_id: int, specialization: str = "",
) -> bool:
    """Заводит владельцу карточку мастера в своём салоне. True — завела.

    Нужна в двух местах (подключение в соло-режиме и кнопка «создать мою
    карточку» в панели) и раньше существовала только внутри /apply для
    режима «для мастера». Без карточки к человеку нельзя записаться, поэтому
    для того, кто работает один, это не опция, а обязательный шаг.

    Мастер у пользователя может быть только один (masters.user_id уникален):
    если человек уже работает мастером — в этом салоне или в чужом — не
    трогаем. Вызывающий сам решает, что сказать в этом случае.

    Исключение — собственная погашенная карточка в ЭТОМ же салоне: так
    выглядит «Удалить карточку мастера» (решение 0016). Вторую строку завести
    нельзя, поэтому «завести заново» значит включить прежнюю — с её услугами,
    отзывами и историей записей. Погашенную карточку из ЧУЖОГО салона не
    переносим: вместе с ней в этот салон уехала бы история записей того.
    """
    existing = (await db.execute(
        select(Master).where(Master.user_id == user_id)
    )).scalar_one_or_none()
    if existing is not None:
        if existing.is_active or existing.salon_id != salon_id:
            return False
        existing.is_active = True
        if specialization.strip():
            existing.specialization = specialization.strip()[:100]
        return True
    db.add(Master(
        user_id=user_id, salon_id=salon_id,
        specialization=(specialization.strip() or "Мастер")[:100],
        experience_years=0, rating=0.0,
    ))
    return True


def _validate_coords(latitude: Optional[float], longitude: Optional[float]) -> bool:
    """True, если координаты присутствуют и в разумных пределах."""
    return (
        latitude is not None and longitude is not None
        and -90 <= latitude <= 90 and -180 <= longitude <= 180
    )

router = APIRouter()


class CustomPlanRequest(BaseModel):
    name: str = Field(default="", max_length=100)
    email: EmailStr = Field(max_length=254)
    phone: str = Field(default="", max_length=32)
    comment: str = Field(default="", max_length=1000)
    employees: int = Field(ge=21, le=500)


@router.post("/custom-plan-request")
@limiter.limit("5/hour")
async def create_custom_plan_request(
    request: Request,
    body: CustomPlanRequest,
    db: AsyncSession = Depends(get_db),
):
    """Запрос индивидуального тарифа из калькулятора; доступен без аккаунта."""
    email = str(body.email).strip()

    name = " ".join(body.name.split())
    phone = " ".join(body.phone.split())
    comment = body.comment.strip()
    text = (
        "Запрос индивидуального тарифа\n"
        f"Сотрудников: {body.employees}\n"
        f"Имя: {name or 'не указано'}\n"
        f"Email для ответа: {email}\n"
        f"Телефон для связи: {phone or 'не указан'}\n"
        f"Комментарий: {comment or 'не указан'}"
    )
    from app.models.models import NotifyChannel, SupportTopic
    from app.services.support import create_request

    support_request = await create_request(
        db,
        topic=SupportTopic.QUESTION,
        text=text,
        channel=NotifyChannel.EMAIL,
        alert_title="Запрос индивидуального тарифа",
        alert_body=text,
    )
    return {"status": "received", "request_id": support_request.id}


async def get_current_salon(
    salon_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Salon:
    """
    Резолвит салон, к которому у текущего пользователя есть активное членство
    (owner или admin). Без salon_id — берётся салон, где он создатель, иначе
    первый по дате. Не проверяет конкретное право — только сам факт членства;
    эндпоинты, требующие большего, дополнительно вызывают check_salon_permission.
    """
    resolved_id = await get_user_primary_salon_id(db, current_user.id, salon_id)
    if resolved_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="У вас пока нет привязанного салона. Заполните заявку на подключение."
        )
    # eager load photos: SalonResponse сериализует salon.photos, а у AsyncSession
    # нет implicit lazy load для relationship (тот же класс бага, что был в
    # chat.py) — грузим сразу, чтобы ни один потребитель этой зависимости
    # не padал на сериализации.
    salon = (await db.execute(
        select(Salon).options(selectinload(Salon.photos)).where(Salon.id == resolved_id)
    )).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Салон не найден")
    return salon


# Оставлено для обратной совместимости импортов из других модулей.
get_owner_salon = get_current_salon


def _acceptance_error(offer, personal, offer_version, consent_version):
    if offer != "1":
        return "Нужно принять лицензионную оферту для бизнеса."
    if personal != "1":
        return "Отметьте согласие на обработку персональных данных."
    if (offer_version, consent_version) != (BUSINESS_OFFER_VERSION, LEGAL_VERSION):
        return "Обновите страницу и ознакомьтесь с действующими редакциями документов."
    return None


def _add_business_consents(db, user, request, source):
    add_consents(
        db, versions=[(ConsentDocument.OFFER, BUSINESS_OFFER_VERSION),
                      (ConsentDocument.PD_CONSENT, LEGAL_VERSION)],
        source=source, user_id=user.id, phone=user.phone, request=request,
    )


def _booking_agreement(user, now):
    return {
        "offer_version": BUSINESS_OFFER_VERSION,
        "processing_version": PROCESSING_TERMS_VERSION,
        "accepted_by_user_id": user.id,
        "accepted_at": now.isoformat(),
    }


@router.post("/my-salon/booking-agreement")
async def accept_booking_agreement(
    request: Request,
    salon_id: int = Form(...),
    offer_version: str = Form(""),
    processing_version: str = Form(""),
    offer_accepted: str = Form(""),
    processing_accepted: str = Form(""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await check_salon_permission(db, current_user, salon_id, "manage_tariff")
    if membership is None:
        membership = await get_salon_membership(db, current_user.id, salon_id)
    if not membership or membership.role != SalonRole.OWNER:
        raise HTTPException(status_code=403, detail="Подтвердить документы может владелец кабинета.")
    if (offer_accepted, processing_accepted, offer_version, processing_version) != (
        "1", "1", BUSINESS_OFFER_VERSION, PROCESSING_TERMS_VERSION,
    ):
        raise HTTPException(status_code=400, detail="Подтвердите действующие редакции оферты и поручения.")
    salon = await db.scalar(select(Salon).where(Salon.id == salon_id).with_for_update())
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    if not salon.booking_agreement:
        now = datetime.now(timezone.utc)
        salon.booking_agreement = _booking_agreement(current_user, now)
        add_consents(db, versions=[(ConsentDocument.OFFER, BUSINESS_OFFER_VERSION)],
                     source="beauty_booking_agreement", user_id=current_user.id,
                     phone=current_user.phone, request=request)
        await db.commit()
    return RedirectResponse(f"/business/dashboard?tab=billing&salon_id={salon_id}", status_code=303)


# ========== POST-эндпоинт (создание И обновление салона) ==========
@router.post("/my-salon")
async def create_or_update_salon(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    address: str = Form(...),
    city: str = Form(""),
    phone: str = Form(...),
    email: str = Form(""),
    method_override: str = Form(""),
    salon_id: Optional[int] = Form(None),
    offer_accepted: str = Form(""),
    offer_version: str = Form(""),
    processing_accepted: str = Form(""),
    processing_version: str = Form(""),
    pd_consent: str = Form(""),
    consent_version: str = Form(""),
    latitude: Optional[float] = Form(None),
    longitude: Optional[float] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    """Создание ИЛИ обновление салона через веб-форму."""
    from app.web.auth import get_current_user_from_cookie

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    # Если method_override=put — это обновление существующего салона
    if method_override == "put":
        resolved_id = await get_user_primary_salon_id(db, user.id, salon_id)
        if resolved_id is None:
            return RedirectResponse(url="/business/register-salon", status_code=302)
        try:
            await check_salon_permission(db, user, resolved_id, "manage_salon")
        except HTTPException:
            return HTMLResponse(content="Недостаточно прав для изменения салона", status_code=403)

        salon = (await db.execute(select(Salon).where(Salon.id == resolved_id))).scalar_one_or_none()
        if salon is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Салон не найден")
        salon.name = name
        salon.description = description
        salon.address = address
        from app.web.cities import normalize_city
        if city.strip():
            canonical_city = normalize_city(city)
            salon.city = canonical_city or city.strip()
        salon.phone = phone
        salon.email = email.strip() or None
        await db.commit()
        return RedirectResponse(url="/business/dashboard?updated=1", status_code=302)

    # Иначе — создание нового салона (ЗАЯВКА). Требуем согласие с офертой;
    # салон создаётся в статусе pending (модель по умолчанию) — виден только
    # владельцу для настройки, публично не показывается и запись закрыта, пока
    # платформа не подтвердит договор (см. модерацию в админ-панели).
    error = _acceptance_error(offer_accepted, pd_consent, offer_version, consent_version)
    if processing_accepted and (processing_accepted, processing_version) != ("1", PROCESSING_TERMS_VERSION):
        error = "Обновите страницу и ознакомьтесь с действующей редакцией поручения."
    if error:
        from app.web.pages.register_salon import render_register_salon_page
        return HTMLResponse(content=render_register_salon_page(user, error=error), status_code=400)

    from app.web.cities import normalize_city
    canonical_city = normalize_city(city) if city and city.strip() else None
    if city and city.strip() and canonical_city is None:
        from app.web.pages.register_salon import render_register_salon_page
        return HTMLResponse(
            content=render_register_salon_page(user, error="Выберите город из списка."),
            status_code=400,
        )
    if canonical_city:
        city = canonical_city

    # С подключённым геокодером (YANDEX_MAPS_API_KEY) адрес обязан прийти
    # с координатами из подсказок — иначе салон получил бы московские
    # координаты по умолчанию и никогда не нашёлся бы в поиске «рядом».
    # Без ключа (лок. разработка/тесты) — старое поведение с дефолтом.
    if settings.YANDEX_MAPS_API_KEY:
        if not _validate_coords(latitude, longitude):
            from app.web.pages.register_salon import render_register_salon_page
            return HTMLResponse(
                content=render_register_salon_page(
                    user, error="Выберите адрес из подсказок, чтобы мы могли определить точное расположение салона."
                ),
                status_code=400,
            )
        salon_latitude, salon_longitude = latitude, longitude
    else:
        salon_latitude, salon_longitude = 55.7558, 37.6173

    # Лимита на число салонов на владельца сейчас нет (тарифы нигде не enforced).
    accepted_at = datetime.now(timezone.utc)
    salon = Salon(
        creator_id=user.id,
        name=name,
        description=description,
        address=address,
        city=city,
        phone=phone,
        email=email.strip() or None,
        latitude=salon_latitude,
        longitude=salon_longitude,
        rating=0.0,
        reviews_count=0,
        is_active=True,
        moderation_status=SalonModerationStatus.PENDING,
        offer_accepted_at=accepted_at,
        booking_agreement=_booking_agreement(user, accepted_at) if processing_accepted else None,
    )
    db.add(salon)
    await db.flush()  # получить salon.id до commit

    db.add(SalonMember(
        salon_id=salon.id,
        user_id=user.id,
        role=SalonRole.OWNER,
        is_creator=True,
        permissions=dict(OWNER_DEFAULT_PERMISSIONS),
        is_active=True,
    ))
    _add_business_consents(db, user, request, "register_salon")
    await db.commit()
    await db.refresh(salon)

    from app.services.notifications import notify_admins
    await notify_admins(db, "Новая заявка на подключение салона",
                        f"«{salon.name}», тел. {salon.phone}. Одобрить/отклонить — админ-панель → Заявки.")
    return RedirectResponse(
        url=f"/business/dashboard?success=1&salon_id={salon.id}",
        status_code=302,
    )


@router.post("/apply")
async def apply_business(
    request: Request,
    salon_name: str = Form(...),
    phone: str = Form(...),
    contact_name: str = Form(""),
    email: str = Form(""),
    experience: str = Form(""),
    plan: str = Form("business"),
    offer_accepted: str = Form(""),
    offer_version: str = Form(""),
    processing_accepted: str = Form(""),
    processing_version: str = Form(""),
    pd_consent: str = Form(""),
    consent_version: str = Form(""),
    for_master: str = Form(""),
    specialization: str = Form(""),
    panel_mode: str = Form("solo"),
    db: AsyncSession = Depends(get_db),
):
    """Заявка на подключение салона со страницы /business/checkout.

    panel_mode — ответ на вопрос «работаете один или с командой» (решение 0007):
    задаёт набор разделов панели. В режиме for_master вопрос не задаём — ответ
    известен заранее, поэтому присланное значение там игнорируется.

    for_master=1 — частный мастер (лендинг /dlya-masterov): «салон» из одного
    человека, и мастером в нём сразу заводится сам владелец. Без этого
    частному мастеру пришлось бы искать в кабинете «добавить сотрудника» и
    вписывать туда собственный телефон — иначе к нему нельзя записаться.

    Метки рекламы (utm_*, yclid, landing) приходят полями формы и сохраняются
    в ad_attributions — учёт подключений из рекламы без cookie.

    Создаёт салон-заявку (pending), повышает пользователя до BUSINESS и заводит
    владельцем — чтобы он мог дозаполнить салон в кабинете. Публично салон не
    виден и запись закрыта до одобрения администратором (см. модерацию).
    """
    from app.web.auth import get_current_user_from_cookie

    user = await get_current_user_from_cookie(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Войдите или зарегистрируйтесь, чтобы подать заявку.")
    error = _acceptance_error(offer_accepted, pd_consent, offer_version, consent_version)
    if processing_accepted and (processing_accepted, processing_version) != ("1", PROCESSING_TERMS_VERSION):
        error = "Обновите страницу и ознакомьтесь с действующей редакцией поручения."
    if error:
        raise HTTPException(status_code=400, detail=error)

    # Частный мастер с лендинга — всегда «работаю один», что бы ни пришло в
    # форме: там этот вопрос не задаётся. В остальных случаях верим ответу, а
    # неизвестное значение трактуем как solo (так же, как default модели).
    mode = (
        SalonPanelMode.SOLO if for_master == "1"
        else (SalonPanelMode.TEAM if panel_mode.strip() == "team" else SalonPanelMode.SOLO)
    )

    accepted_at = datetime.now(timezone.utc)
    salon = Salon(
        creator_id=user.id,
        name=salon_name.strip() or "Салон",
        description="",
        address="",  # владелец дозаполнит в кабинете, пока заявка на модерации
        phone=phone.strip(),
        latitude=55.7558, longitude=37.6173,
        rating=0.0, reviews_count=0, is_active=True,
        moderation_status=SalonModerationStatus.PENDING,
        offer_accepted_at=accepted_at,
        booking_agreement=_booking_agreement(user, accepted_at) if processing_accepted else None,
        business_tier=(plan.strip() or None),
        panel_mode=mode,
    )
    db.add(salon)
    await db.flush()
    db.add(SalonMember(
        salon_id=salon.id, user_id=user.id, role=SalonRole.OWNER,
        is_creator=True, permissions=dict(OWNER_DEFAULT_PERMISSIONS), is_active=True,
    ))
    # Кто работает один — тот и есть мастер своего салона: заводим карточку
    # сразу, иначе к нему нельзя записаться, а искать «добавить сотрудника»,
    # чтобы вписать туда себя, люди не догадываются (на проде так и вышло).
    if mode is SalonPanelMode.SOLO:
        await ensure_owner_master(db, salon.id, user.id, specialization)
    # Повышаем до BUSINESS: владелец получает кабинет (с баннером «на модерации»),
    # но салон невидим публично и запись закрыта до одобрения.
    # ADMIN не трогаем: это ПОНИЖЕНИЕ, а не повышение — модератор, заведя себе
    # салон, молча терял доступ в админку (роль одна на пользователя).
    if user.role not in (UserRole.BUSINESS, UserRole.ADMIN):
        user.role = UserRole.BUSINESS
    _add_business_consents(db, user, request, "master_checkout" if for_master == "1" else "business_checkout")
    _uid, _salon_id = user.id, salon.id
    await db.commit()

    from app.services.notifications import notify_admins
    await notify_admins(db, "Новая заявка на подключение салона",
                        f"«{salon.name}», тел. {salon.phone}. Одобрить/отклонить — админ-панель → Заявки.")
    from app.services import ad_attribution
    form = await request.form()
    await ad_attribution.record(db, user_id=_uid, salon_id=_salon_id, params=form)
    # salon_id — чек-ауту нужен, чтобы следующим шагом дёрнуть
    # /api/v1/payments/business/init (выбор автопродления, запуск триала/оплаты).
    return {
        "ok": True,
        "redirect": f"/business/dashboard?submitted=1&salon_id={_salon_id}",
        "salon_id": _salon_id,
    }


class SalonArchiveBody(BaseModel):
    archived: bool


@router.post("/my-salon/archive")
async def set_salon_archive(
    salon_id: int,
    body: SalonArchiveBody,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Создатель явно задаёт состояние архива, в том числе при повторе запроса."""
    membership = await get_salon_membership(db, current_user.id, salon_id)
    if membership is None or not membership.is_creator:
        raise HTTPException(status_code=403, detail="Это действие доступно только создателю салона")
    # Новые записи держат совместимую блокировку FOR SHARE до коммита.
    # Архив и запись проходят последовательно, даже если форма уже открыта.
    salon = await db.scalar(select(Salon).where(Salon.id == salon_id).with_for_update())
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    if salon.is_deleted or not salon.is_active:
        raise HTTPException(status_code=409, detail="Удалённый или отключённый салон недоступен для этой операции")

    if (salon.archived_at is not None) != body.archived:
        salon.archived_at = datetime.now(timezone.utc) if body.archived else None
        db.add(AdminAudit(
            actor_id=current_user.id,
            action="archive_salon" if body.archived else "restore_salon_archive",
            target_type="salon", target_id=salon.id, salon_id=salon.id,
            detail="Салон архивирован" if body.archived else "Салон восстановлен из архива",
        ))
        await db.commit()
    return {"archived": body.archived}


@router.delete("/my-salon")
async def delete_salon(
    salon_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Удаление салона — доступно только создателю карточки."""
    membership = await check_salon_permission(db, current_user, salon_id, "manage_salon")
    if membership is not None and not membership.is_creator:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Удалить салон может только его создатель",
        )

    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Салон не найден")

    db.add(AdminAudit(
        actor_id=current_user.id, action="delete_salon",
        target_type="salon", target_id=salon.id, salon_id=salon.id,
        detail=f"Удалён салон «{salon.name}»",
    ))
    # Мягкое удаление: салон скрывается (is_active=False) — из каталога/записи
    # уходит, но брони/отзывы/мастера целы. Hard-delete владельцем ронял 500
    # (ORM обнулял master.salon_id NOT NULL) и снёс бы всю историю салона.
    salon.is_active = False
    salon.is_deleted = True
    await db.commit()
    return {"status": "deleted"}


@router.post("/my-salon/guest-toggle")
async def toggle_guest_booking(
    salon_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Включить/выключить приём записей без регистрации (owner/manage_salon)."""
    await check_salon_permission(db, current_user, salon_id, "manage_salon")
    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    salon.guest_booking_enabled = not salon.guest_booking_enabled
    await db.commit()
    return {"guest_booking_enabled": salon.guest_booking_enabled}


def _settings_redirect(salon_id: int, mode: SalonPanelMode) -> RedirectResponse:
    """Назад в настройки салона. Адрес собираем сами, а не берём из формы —
    тогда вопроса об open redirect просто не возникает.

    Раздел зависит от режима: после перехода в «работаю один» вкладки
    «Редактировать салон» больше нет, и вернуть человека надо в «Мою карточку
    мастера», куда переехали те же формы (решение 0009, п. 2). Иначе смена
    режима выбрасывала бы его в «Обзор» — ровно в тот момент, когда он менял
    настройки."""
    tab = panel_sections.settings_key(mode)
    return RedirectResponse(
        url=f"/business/dashboard?salon_id={salon_id}&tab={tab}", status_code=302,
    )


@router.post("/my-salon/panel-mode")
async def set_panel_mode(
    salon_id: int = Form(...),
    mode: str = Form(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Режим бизнеса: «работаю один» / «у меня команда» (решение 0007).

    Набор разделов при смене режима сбрасываем в «как по режиму» — иначе
    человек переключился бы в «команду» и не увидел ни аналитики, ни склада,
    потому что их гасит список, сохранённый в соло-режиме.
    """
    await check_salon_permission(db, current_user, salon_id, "manage_salon")
    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    new_mode = SalonPanelMode.TEAM if mode.strip() == "team" else SalonPanelMode.SOLO
    if new_mode is not salon.panel_mode:
        was = salon.panel_mode
        salon.panel_mode = new_mode
        salon.panel_sections = None
        db.add(AdminAudit(
            actor_id=current_user.id, action="salon_panel_mode",
            target_type="salon", target_id=salon.id, salon_id=salon.id,
            detail=f"Режим панели: {was.value} → {new_mode.value}",
        ))
        await db.commit()
    return _settings_redirect(salon_id, salon.panel_mode)


class PanelSectionsRequest(BaseModel):
    """Набор и порядок разделов панели, присланные кнопкой «Готово»."""
    salon_id: int
    sections: List[str] = []


@router.post("/my-salon/panel-sections")
async def set_panel_sections(
    body: PanelSectionsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Какие разделы панели показывать и в каком порядке.

    Одним запросом на всю правку, а не после каждого действия: шесть
    перестановок — шесть шансов сохранить половину на плохой связи.

    Обязательные разделы и «Обзор» первым сервер расставляет сам, независимо
    от присланного списка (см. panel_sections): подделанный запрос не должен
    оставить салон без «Тарифа» или «Настроек».
    """
    await check_salon_permission(db, current_user, body.salon_id, "manage_salon")
    salon = (await db.execute(select(Salon).where(Salon.id == body.salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    before_order = panel_sections.ordered_keys(salon)
    before = frozenset(before_order)
    salon.panel_sections = panel_sections.normalize(salon.panel_mode, body.sections)
    after_order = panel_sections.ordered_keys(salon)
    after = frozenset(after_order)

    parts = []
    turned_on = sorted(panel_sections.LABELS[k] for k in after - before)
    turned_off = sorted(panel_sections.LABELS[k] for k in before - after)
    if turned_on:
        parts.append("включены: " + ", ".join(turned_on))
    if turned_off:
        parts.append("выключены: " + ", ".join(turned_off))
    # Перестановку тоже записываем: состав не менялся, а панель у владельца
    # выглядит иначе — без записи потом не ответить, почему.
    if [k for k in before_order if k in after] != [k for k in after_order if k in before]:
        parts.append("изменён порядок: " + ", ".join(
            panel_sections.LABELS[k] for k in after_order
        ))
    if parts:
        db.add(AdminAudit(
            actor_id=current_user.id, action="salon_panel_sections",
            target_type="salon", target_id=salon.id, salon_id=salon.id,
            detail="Разделы панели — " + "; ".join(parts),
        ))
    await db.commit()
    return {"ok": True, "sections": after_order}


@router.post("/my-salon/master-card")
async def create_own_master_card(
    salon_id: int = Form(...),
    specialization: str = Form(""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Завести себе карточку мастера в своём салоне (соло-режим, кнопка в
    разделе «Моя карточка мастера»). Найма в соло нет, значит завести себя
    должно быть чем-то одним — без этого к человеку нельзя записаться."""
    await check_salon_permission(db, current_user, salon_id, "manage_masters")
    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    created = await ensure_owner_master(db, salon_id, current_user.id, specialization)
    if created:
        db.add(AdminAudit(
            actor_id=current_user.id, action="create_own_master_card",
            target_type="salon", target_id=salon.id, salon_id=salon.id,
            detail="Владелец завёл себе карточку мастера",
        ))
        try:
            await db.commit()
        except IntegrityError:
            # Двойной клик: два запроса успели пройти проверку до того, как
            # первый закоммитился, и второй упёрся в уникальный masters.user_id.
            # Карточка уже есть — это ровно то, чего человек добивался, поэтому
            # молча уводим туда же, а не показываем ошибку (см. историю с
            # двойной отправкой регистрации).
            await db.rollback()
        else:
            from app.api.v1.endpoints.master import _sync_billing_headcount
            await _sync_billing_headcount(db, salon_id)
    return RedirectResponse(
        url=f"/business/dashboard?salon_id={salon_id}&tab=employees", status_code=302,
    )


@router.post("/my-salon/master-card/delete")
async def delete_own_master_card(
    request: Request,
    salon_id: int = Form(...),
    confirm: str = Form(""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """«Удалить мою карточку мастера» (решение 0016, п. 2).

    Человек перестаёт быть мастером, аккаунт остаётся. Будущие записи к
    карточке отменяются с уведомлением клиентам — по тому же правилу, что при
    удалении аккаунта. Записи вернуть нельзя, поэтому без явной галочки
    подтверждения (поле confirm) ничего не делаем: одного JS-диалога мало,
    форма должна быть безопасна и без скриптов.
    """
    from app.services.departure import remove_own_master_card

    back = f"/business/dashboard?salon_id={salon_id}&tab=employees"
    master = (await db.execute(
        select(Master).where(
            Master.user_id == current_user.id,
            Master.salon_id == salon_id,
            Master.is_active == True,  # noqa: E712
        )
    )).scalar_one_or_none()
    if master is None:
        # Уже удалена (повторный клик) или карточка в другом салоне —
        # возвращаем в раздел, где видно настоящее состояние.
        return RedirectResponse(url=back, status_code=302)
    if confirm != "1":
        return RedirectResponse(url=back + "&error=card_delete_unconfirmed", status_code=302)

    await remove_own_master_card(
        db, master, actor_id=current_user.id, base_url=str(request.base_url),
    )
    return RedirectResponse(url=back + "&card_deleted=1", status_code=302)


@router.post("/my-salon/visibility-toggle")
async def toggle_salon_visibility(
    salon_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Скрыть/показать салон на платформе (owner/manage_salon).

    В отличие от удаления — обратимо: салон и все его данные остаются как
    есть, просто убирается из каталога/поиска/записи, пока владелец сам не
    включит обратно.
    """
    await check_salon_permission(db, current_user, salon_id, "manage_salon")
    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")

    if salon.is_hidden:
        # Хотят показать обратно — но если доступ по тарифу истёк, каталог всё
        # равно не покажет салон (фильтр по access_until). Без явной ошибки
        # владелец щёлкал бы тумблер и не понимал, почему салона нет.
        if not has_access(salon):
            raise HTTPException(
                status_code=409,
                detail="Сначала оплатите подписку — салон появится в каталоге автоматически после оплаты",
            )
        if needs_booking_agreement(salon):
            raise HTTPException(status_code=409, detail="Подтвердите оферту и поручение во вкладке «Тариф».")
        salon.is_hidden = False
        salon.hidden_reason = None
    else:
        salon.is_hidden = True
        salon.hidden_reason = None  # скрыт вручную владельцем, не биллингом

    await db.commit()
    return {"is_hidden": salon.is_hidden}


@router.post("/my-salon/publish")
async def publish_salon(
    salon_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Опубликовать салон после прохождения модерации (owner/manage_salon).

    Одобрение админом больше не выводит салон в каталог само по себе — владелец
    делает это вручную. Разовый шлюз: проставляет published_at один раз, дальше
    видимостью рулит тумблер «скрыть/показать» (is_hidden). Идемпотентно —
    повторный вызов ничего не ломает.
    """
    from datetime import datetime, timezone as _tz
    await check_salon_permission(db, current_user, salon_id, "manage_salon")
    salon = (await db.execute(select(Salon).where(Salon.id == salon_id))).scalar_one_or_none()
    if salon is None:
        raise HTTPException(status_code=404, detail="Салон не найден")
    if salon.moderation_status != SalonModerationStatus.APPROVED:
        raise HTTPException(status_code=409, detail="Салон ещё не прошёл модерацию")
    if salon.subscription_status == SalonSubscriptionStatus.NONE:
        raise HTTPException(status_code=409, detail="Сначала выберите тариф — без него публикация недоступна")
    if needs_booking_agreement(salon):
        raise HTTPException(status_code=409, detail="Подтвердите оферту и поручение во вкладке «Тариф».")
    if salon.published_at is None:
        salon.published_at = datetime.now(_tz.utc)
        await db.commit()
    return {"published": True, "published_at": salon.published_at.isoformat()}


# ── Вечерние окна со скидкой ─────────────────────────────────────────────────
from app.services.evening_deals_service import deal_to_dict as _deal_dict


class EveningDealBody(BaseModel):
    enabled: bool = False
    discount_percent: int = 0
    evening_from: str = "17:00"
    evening_to: str = "21:00"
    weekdays: List[int] = []
    service_ids: List[int] = []


@router.get("/my-salon/evening-deal")
async def get_evening_deal(
    salon_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Текущая настройка «вечерних окон со скидкой» салона (owner/manage_salon)."""
    await check_salon_permission(db, current_user, salon_id, "manage_salon")
    deal = (await db.execute(
        select(SalonEveningDeal).where(SalonEveningDeal.salon_id == salon_id)
    )).scalar_one_or_none()
    return _deal_dict(deal)


@router.post("/my-salon/evening-deal")
async def set_evening_deal(
    salon_id: int,
    body: EveningDealBody,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Включить/настроить «вечерние окна со скидкой» (owner/manage_salon).

    Upsert настройки салона. Валидация: скидка 1..99 при включении, диапазон
    вечера корректный, дни 0..6, услуги — из этого салона.
    """
    from datetime import time as _time
    await check_salon_permission(db, current_user, salon_id, "manage_salon")

    def _invalid_body(field: str, message: str) -> HTTPException:
        return HTTPException(
            status_code=422,
            detail=[{
                "loc": ["body", field],
                "msg": message,
                "type": "value_error",
            }],
        )

    def _parse_hm(v: str, field: str) -> _time:
        try:
            hh, mm = v.split(":")
            return _time(int(hh), int(mm))
        except (ValueError, TypeError):
            raise _invalid_body(field, "Некорректное время (нужно ЧЧ:ММ)") from None

    ev_from = _parse_hm(body.evening_from, "evening_from")
    ev_to = _parse_hm(body.evening_to, "evening_to")
    if body.enabled:
        if not (1 <= body.discount_percent <= 99):
            raise _invalid_body("discount_percent", "Скидка должна быть от 1 до 99%")
        if ev_from >= ev_to:
            raise _invalid_body("evening_from", "Начало вечера должно быть раньше конца")
    weekdays = sorted({d for d in body.weekdays if 0 <= d <= 6})
    # Услуги — только активные услуги мастеров этого салона.
    valid_ids = set((await db.execute(
        select(Service.id).join(Master, Master.id == Service.master_id)
        .where(Master.salon_id == salon_id)
    )).scalars().all())
    service_ids = sorted({s for s in body.service_ids if s in valid_ids})

    deal = (await db.execute(
        select(SalonEveningDeal).where(SalonEveningDeal.salon_id == salon_id)
    )).scalar_one_or_none()
    if deal is None:
        deal = SalonEveningDeal(salon_id=salon_id)
        db.add(deal)
    deal.enabled = body.enabled
    deal.discount_percent = body.discount_percent
    deal.evening_from = ev_from
    deal.evening_to = ev_to
    deal.weekdays = weekdays
    deal.service_ids = service_ids
    await db.commit()
    await db.refresh(deal)
    return _deal_dict(deal)


@router.get("/my-salon", response_model=SalonResponse)
async def get_my_salon(
    salon: Salon = Depends(get_current_salon)
):
    """Возвращает карточку салона текущего пользователя."""
    return salon


@router.put("/my-salon", response_model=SalonResponse)
async def update_my_salon(
    update_data: SalonUpdateRequest,
    salon: Salon = Depends(get_current_salon),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Обновляет информацию о своём салоне (API)."""
    await check_salon_permission(db, current_user, salon.id, "manage_salon")

    if update_data.name is not None:
        salon.name = update_data.name
    if update_data.description is not None:
        salon.description = update_data.description
    if update_data.phone is not None:
        salon.phone = update_data.phone
    if update_data.address is not None:
        address_changed = update_data.address != salon.address
        # Меняем адрес и подключён геокодер → координаты из подсказок
        # обязательны, иначе салон останется на старой/дефолтной точке.
        if address_changed and settings.YANDEX_MAPS_API_KEY:
            if not _validate_coords(update_data.latitude, update_data.longitude):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Выберите адрес из подсказок, чтобы определить точные координаты",
                )
        salon.address = update_data.address
    if update_data.city is not None:
        from app.web.cities import RUSSIAN_CITIES
        if update_data.city not in RUSSIAN_CITIES:
            raise HTTPException(status_code=400, detail="Выберите город из списка")
        salon.city = update_data.city
    if _validate_coords(update_data.latitude, update_data.longitude):
        salon.latitude = update_data.latitude
        salon.longitude = update_data.longitude
    if update_data.working_hours is not None:
        salon.working_hours = update_data.working_hours
    if update_data.email is not None:
        email = update_data.email.strip()
        if email and ("@" not in email or "." not in email.split("@")[-1]):
            raise HTTPException(status_code=400, detail="Некорректный email салона")
        salon.email = email or None  # пустая строка = очистить почту

    # Обработка фото
    if update_data.photos is not None:
        # Удаляем все старые фото
        old_photos = await db.execute(
            select(SalonPhoto).where(SalonPhoto.salon_id == salon.id)
        )
        for photo in old_photos.scalars().all():
            await db.delete(photo)
        # Добавляем новые
        for url in update_data.photos:
            new_photo = SalonPhoto(salon_id=salon.id, url=url)
            db.add(new_photo)

    if update_data.logo_url is not None:
        salon.logo_url = update_data.logo_url

    await db.commit()
    await db.refresh(salon)

    # Загружаем фото для ответа
    photos_result = await db.execute(select(SalonPhoto).where(SalonPhoto.salon_id == salon.id))
    salon.photos = list(photos_result.scalars().all())

    return salon


@router.get("/my-salon/masters", response_model=List[MasterResponse])
async def get_my_masters(
    salon: Salon = Depends(get_current_salon),
    db: AsyncSession = Depends(get_db)
):
    """Список всех мастеров моего салона."""
    result = await db.execute(
        select(Master).where(Master.salon_id == salon.id)
    )
    return result.scalars().all()


@router.get("/my-salon/promotions", response_model=List[PromotionResponse])
async def get_my_promotions(
    salon: Salon = Depends(get_current_salon),
    db: AsyncSession = Depends(get_db)
):
    """Список акций моего салона."""
    result = await db.execute(
        select(Promotion).where(Promotion.salon_id == salon.id)
    )
    return result.scalars().all()


@router.post("/my-salon/promotions", response_model=PromotionResponse, status_code=status.HTTP_201_CREATED)
async def create_promotion(
    promotion_data: PromotionResponse,
    salon: Salon = Depends(get_current_salon),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Создаёт новую акцию для салона."""
    await check_salon_permission(db, current_user, salon.id, "manage_promotions")

    new_promotion = Promotion(
        salon_id=salon.id,
        title=promotion_data.title,
        description=promotion_data.description,
        tag=promotion_data.tag
    )
    db.add(new_promotion)
    await db.commit()
    await db.refresh(new_promotion)
    return new_promotion


@router.post("/my-salon/promotions/{promo_id}/update")
async def update_promotion_web(
    promo_id: int,
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    tag: str = Form(...),
    db: AsyncSession = Depends(get_db)
):
    """Обновление акции через веб-форму (требуется право manage_promotions)."""
    from app.web.auth import get_current_user_from_cookie
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    promo = (await db.execute(select(Promotion).where(Promotion.id == promo_id))).scalar_one_or_none()
    if not promo:
        return HTMLResponse(content="Акция не найдена", status_code=404)

    try:
        await check_salon_permission(db, user, promo.salon_id, "manage_promotions")
    except HTTPException:
        return HTMLResponse(content="Недостаточно прав для управления акциями", status_code=403)

    promo.title = title
    promo.description = description
    promo.tag = tag
    await db.commit()

    return RedirectResponse(url="/business/dashboard?tab=promos&updated=1", status_code=302)


@router.get("/my-salon/dashboard")
async def get_business_dashboard(
    salon: Salon = Depends(get_current_salon),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Возвращает сводку для панели бизнеса."""
    from app.models.models import Booking, BookingStatus, PAID_BOOKING_STATUSES
    from sqlalchemy import func as sql_func
    from datetime import datetime, timedelta

    # salon.masters — ленивая связь; в async-сессии обращение к ней вне
    # greenlet-контекста роняло эндпоинт в 500 на КАЖДОМ запросе. Берём
    # идентификаторы мастеров явным запросом.
    master_ids = list((await db.execute(
        select(Master.id).where(Master.salon_id == salon.id)
    )).scalars().all())
    masters_count = len(master_ids)

    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)

    bookings_today = await db.execute(
        select(sql_func.count(Booking.id)).where(
            Booking.master_id.in_(master_ids),
            Booking.start_time >= today_start,
            Booking.start_time < today_end
        )
    )
    today_count = bookings_today.scalar() or 0

    # Выручка — только тем, у кого есть view_finances (создатель — всегда).
    revenue = None
    membership = await get_salon_membership(db, current_user.id, salon.id)
    can_view_finances = membership is not None and (
        membership.is_creator or membership.permissions.get("view_finances", False)
    )
    if can_view_finances:
        month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        revenue_month = await db.execute(
            select(sql_func.sum(Booking.final_price)).where(
                Booking.master_id.in_(master_ids),
                Booking.start_time >= month_start,
                Booking.status.in_(PAID_BOOKING_STATUSES)
            )
        )
        revenue = revenue_month.scalar() or 0

    return {
        "salon_name": salon.name,
        "masters_count": masters_count,
        "today_bookings": today_count,
        "monthly_revenue": revenue,
        "rating": salon.rating,
        "reviews_count": salon.reviews_count
    }


@router.get("/my-salon/analytics")
async def get_salon_analytics(
    salon_id: int,
    granularity: Literal["day", "week", "month", "year"] = "day",
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Гранулярная аналитика выручки/записей салона (день/неделя/месяц/год,
    произвольный период) для вкладки «Аналитика» и внешних интеграций.

    Без date_from/date_to подставляется разумное окно по умолчанию под
    гранулярность (см. AnalyticsService.default_range).
    """
    await check_salon_permission(db, current_user, salon_id, "view_finances")

    default_from, default_to = AnalyticsService.default_range(granularity)
    date_from = date_from or default_from
    date_to = date_to or default_to

    master_ids = await AnalyticsService.master_ids_for_salon(db, salon_id)
    try:
        points = await AnalyticsService.revenue_series(db, master_ids, granularity, date_from, date_to)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    top_services = await AnalyticsService.top_services(db, master_ids, date_from, date_to)

    total_revenue = sum(p["revenue"] for p in points)
    total_bookings = sum(p["bookings_total"] for p in points)
    total_paid = sum(p["bookings_paid"] for p in points)

    return {
        "granularity": granularity,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "points": points,
        "summary": {
            "total_revenue": total_revenue,
            "total_bookings": total_bookings,
            "avg_check": (total_revenue // total_paid) if total_paid else 0,
        },
        "top_services": top_services,
    }


@router.get("/my-salon/analytics/day")
async def get_salon_analytics_day(
    salon_id: int,
    date: date,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Список операций за один день — для аккордеона «детали дня» под графиком
    аналитики (доступно при группировке по дням)."""
    await check_salon_permission(db, current_user, salon_id, "view_finances")
    master_ids = await AnalyticsService.master_ids_for_salon(db, salon_id)
    operations = await AnalyticsService.day_operations(db, master_ids, date)
    return {"date": date.isoformat(), "operations": operations}


@router.get("/my-salon/bookings")
async def list_my_salon_bookings(
    salon: Salon = Depends(get_current_salon),
    db: AsyncSession = Depends(get_db),
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    master_id: Optional[int] = None,
    status_filter: Optional[str] = None,
):
    """Список броней салона с фильтрами — данные для вкладки «Записи» /
    внешних интеграций. Формат дат: YYYY-MM-DD."""
    from datetime import datetime, timedelta
    from app.models.models import Booking, BookingStatus, Service as ServiceModel, Master as MasterModel

    master_ids_result = await db.execute(select(MasterModel.id).where(MasterModel.salon_id == salon.id))
    master_ids = [row[0] for row in master_ids_result.all()]
    if not master_ids:
        return []

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        start = datetime.strptime(date_from, "%Y-%m-%d") if date_from else today - timedelta(days=30)
        end = (datetime.strptime(date_to, "%Y-%m-%d") if date_to else today) + timedelta(days=1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Формат даты: YYYY-MM-DD")

    query = (
        select(Booking, ServiceModel)
        .join(ServiceModel, ServiceModel.id == Booking.service_id)
        .where(Booking.master_id.in_(master_ids), Booking.start_time >= start, Booking.start_time < end)
    )
    if master_id:
        query = query.where(Booking.master_id == master_id)
    if status_filter:
        try:
            query = query.where(Booking.status == BookingStatus(status_filter))
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный статус брони")

    result = await db.execute(query.order_by(Booking.start_time.desc()).limit(200))
    return [
        {
            "id": b.id,
            "client_id": b.client_id,
            "master_id": b.master_id,
            "service_name": s.name,
            "start_time": b.start_time.isoformat(),
            "status": b.status.value,
            "final_price": b.final_price or s.price,
            "consumption_reported": b.consumption_reported,
        }
        for b, s in result.all()
    ]


@router.post("/my-salon/promotions/web")
async def create_promotion_web(
    request: Request,
    title: str = Form(...),
    description: str = Form(""),
    tag: str = Form(...),
    salon_id: Optional[int] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    """Создание акции через веб-форму."""
    from app.web.auth import get_current_user_from_cookie

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    resolved_id = await get_user_primary_salon_id(db, user.id, salon_id)
    if resolved_id is None:
        return RedirectResponse(url="/business/register-salon", status_code=302)
    try:
        await check_salon_permission(db, user, resolved_id, "manage_promotions")
    except HTTPException:
        return HTMLResponse(content="Недостаточно прав для управления акциями", status_code=403)

    promo = Promotion(
        salon_id=resolved_id,
        title=title,
        description=description,
        tag=tag
    )
    db.add(promo)
    await db.commit()

    return RedirectResponse(url="/business/dashboard?tab=promos&added=1", status_code=302)


@router.post("/my-salon/promotions/{promo_id}/delete")
async def delete_promotion_web(
    promo_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """Удаление акции."""
    from app.web.auth import get_current_user_from_cookie

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    promo = (await db.execute(select(Promotion).where(Promotion.id == promo_id))).scalar_one_or_none()
    if not promo:
        return HTMLResponse(content="Акция не найдена", status_code=404)

    try:
        await check_salon_permission(db, user, promo.salon_id, "manage_promotions")
    except HTTPException:
        return HTMLResponse(content="Недостаточно прав для управления акциями", status_code=403)

    await db.delete(promo)
    await db.commit()

    return RedirectResponse(url="/business/dashboard?tab=promos&deleted=1", status_code=302)


# ========== Карточка клиента: заметки ==========
class ClientNoteCreateRequest(BaseModel):
    text: str


@router.post("/my-salon/clients/{client_id}/notes", status_code=status.HTTP_201_CREATED)
async def create_client_note(
    client_id: int,
    note_data: ClientNoteCreateRequest,
    salon: Salon = Depends(get_current_salon),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Добавляет заметку на карточку клиента. Доступно любому активному
    участнику салона — как и сама вкладка «Клиенты», без отдельного права."""
    text = note_data.text.strip()
    if not text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Текст заметки не может быть пустым")
    # Заметка — только на клиента этого салона (решение 0017, п. 2). Одна и та
    # же 404 и для несуществующего id, и для чужого человека: различать их
    # значило бы подсказывать, какие id в сервисе заняты.
    from app.services.salon_clients import is_salon_client
    if not await is_salon_client(db, salon.id, client_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Клиент не найден")

    note = ClientNote(
        salon_id=salon.id,
        client_id=client_id,
        author_id=current_user.id,
        text=text,
    )
    db.add(note)
    await db.commit()
    await db.refresh(note)
    return {"id": note.id, "text": note.text, "created_at": note.created_at.isoformat()}


# ========== Promo-модели салона (вкладка «Модели») ==========
class SalonModelCreateRequest(BaseModel):
    phone: str
    stage_name: Optional[str] = None
    bio: Optional[str] = None
    photo_url: Optional[str] = None


@router.get("/my-salon/models")
async def list_salon_models(
    salon: Salon = Depends(get_current_salon),
    db: AsyncSession = Depends(get_db),
):
    """Список promo-моделей, привязанных к салону."""
    result = await db.execute(
        select(SalonModel, User)
        .join(User, User.id == SalonModel.user_id)
        .where(SalonModel.salon_id == salon.id, SalonModel.is_active == True)
        .order_by(SalonModel.created_at.desc())
    )
    return [
        {
            "id": sm.id, "user_id": u.id, "full_name": u.full_name, "phone": u.phone,
            "stage_name": sm.stage_name, "bio": sm.bio, "photo_url": sm.photo_url,
        }
        for sm, u in result.all()
    ]


@router.post("/my-salon/models", status_code=status.HTTP_201_CREATED)
async def attach_salon_model(
    payload: SalonModelCreateRequest,
    salon: Salon = Depends(get_current_salon),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Привязывает существующего пользователя с ролью MODEL к салону
    (кастинг/сотрудничество). Новых пользователей здесь не создаём —
    модели регистрируются сами через «Стать моделью»."""
    await check_salon_permission(db, current_user, salon.id, "manage_masters")

    model_user = (await db.execute(select(User).where(User.phone == payload.phone))).scalar_one_or_none()
    if not model_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь с таким телефоном не найден")
    if model_user.role != UserRole.MODEL:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="У этого пользователя нет роли «модель»")

    existing = (await db.execute(
        select(SalonModel).where(SalonModel.salon_id == salon.id, SalonModel.user_id == model_user.id)
    )).scalar_one_or_none()
    if existing:
        if existing.is_active:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Эта модель уже привязана к салону")
        existing.is_active = True
        existing.stage_name = payload.stage_name
        existing.bio = payload.bio
        existing.photo_url = payload.photo_url
        await db.commit()
        return {"id": existing.id, "status": "reattached"}

    salon_model = SalonModel(
        salon_id=salon.id, user_id=model_user.id,
        stage_name=payload.stage_name, bio=payload.bio, photo_url=payload.photo_url,
    )
    db.add(salon_model)
    await db.commit()
    await db.refresh(salon_model)
    return {"id": salon_model.id, "status": "attached"}


@router.delete("/my-salon/models/{model_id}")
async def detach_salon_model(
    model_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Отвязывает promo-модель от салона (мягкое удаление)."""
    salon_model = (await db.execute(select(SalonModel).where(SalonModel.id == model_id))).scalar_one_or_none()
    if not salon_model:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Модель не найдена")

    await check_salon_permission(db, current_user, salon_model.salon_id, "manage_masters")

    salon_model.is_active = False
    await db.commit()
    return {"status": "detached"}
