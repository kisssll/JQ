# app/api/v1/endpoints/guest.py
"""Запись без регистрации (гостевая, по ссылке/QR).

Гость вводит имя+телефон(+email опц.), выбирает мастера/услугу/слот. Бронь
создаётся PENDING — салон подтверждает/отклоняет её вручную (модерация).
Пользователь заводится/переиспользуется по номеру (is_guest); при регистрации
этим номером аккаунт «забирается» (см. auth_web.register_web).
"""
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, Request
from pydantic import BaseModel
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.subscription import has_access, needs_booking_agreement
from app.services.live_accounts import live_master, salon_is_live
from app.models.models import (
    User, UserRole, Salon, Master, Service, Booking, BookingStatus,
    SalonModerationStatus, ConsentDocument,
)
from app.schemas.user import try_normalize_phone
from app.core.security import get_password_hash
from app.core.limiter import limiter
from app.services.booking_service import BookingService, SlotTakenError, commit_booking
from app.services.consent_service import record_consent
from app.services.notifications import notify_booking_created, send_guest_booking_email
from app.utils.timezone import get_salon_time

router = APIRouter()


class GuestBookingRequest(BaseModel):
    salon_id: int
    master_id: int
    service_id: int
    start_time: datetime
    name: str
    phone: str
    email: Optional[str] = None
    pd_consent: bool = False
    consent_version: Optional[str] = None


@router.post("/booking")
@limiter.limit("5/minute")
async def create_guest_booking(
    request: Request,
    data: GuestBookingRequest,
    db: AsyncSession = Depends(get_db),
):
    """Создать гостевую бронь (PENDING). Возвращает токен управления."""
    norm_phone = try_normalize_phone(data.phone)
    if not norm_phone:
        raise HTTPException(status_code=400, detail="Некорректный номер телефона")
    name = (data.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Укажите имя")
    # Форма собирает имя, телефон и почту — те же категории, что и регистрация,
    # поэтому согласие обязательно и здесь.
    if not data.pd_consent:
        raise HTTPException(status_code=400, detail="Отметьте согласие на обработку персональных данных")

    salon = await db.scalar(
        select(Salon).where(Salon.id == data.salon_id, Salon.archived_at.is_(None))
        .with_for_update(of=Salon, read=True)
    )
    if (
        not salon
        or not salon.is_active
        or salon.moderation_status != SalonModerationStatus.APPROVED
        or salon.published_at is None
        # Тариф: подписка салона должна быть живой
        or not has_access(salon)
        or needs_booking_agreement(salon)
        # Аккаунт владельца не отключён (решение 0016, п. 3)
        or not await salon_is_live(db, salon.id)
    ):
        raise HTTPException(status_code=404, detail="Салон недоступен")
    if not salon.guest_booking_enabled:
        raise HTTPException(status_code=403, detail="Салон не принимает записи без регистрации")

    service = (await db.execute(
        select(Service).where(
            Service.id == data.service_id, Service.is_active == True, Service.is_model_practice == False,
        )
    )).scalar_one_or_none()
    if not service or not await db.scalar(
        select(or_(
            Service.master_id == data.master_id,
            Service.assigned_masters.any(Master.id == data.master_id),
        )).where(Service.id == data.service_id)
    ):
        raise HTTPException(status_code=400, detail="Услуга недоступна")

    master = (await db.execute(
        select(Master).where(
            Master.id == data.master_id,
            live_master(),
            Master.salon_id == salon.id,
        )
    )).scalar_one_or_none()
    if not master:
        raise HTTPException(status_code=400, detail="Мастер недоступен")

    start = data.start_time.replace(tzinfo=None)
    # start_time хранится наивным в зоне салона, поэтому «прошедшее время»
    # считаем салонно-локальным «сейчас» — как в обычной записи
    # (endpoints/bookings.py) и как прячет прошедшие окна слот-генератор.
    # С datetime.now() сервера проверка расходилась с показанными окнами: у
    # салона западнее сервера она отвергала свободное время, а у восточного
    # принимала уже прошедшее.
    if start < get_salon_time(salon.timezone).replace(tzinfo=None):
        raise HTTPException(status_code=400, detail="Нельзя записаться на прошедшее время")

    if not await BookingService.is_slot_available(db, data.master_id, start, service.duration_minutes):
        raise HTTPException(status_code=409, detail="Это время уже занято")

    # Reuse/create пользователя по номеру. Номер уникален — дубль невозможен;
    # существующий (гость ИЛИ реальный) переиспользуется.
    user = (await db.execute(select(User).where(User.phone == norm_phone))).scalar_one_or_none()
    if user is None:
        user = User(
            phone=norm_phone,
            full_name=name,
            hashed_password=get_password_hash(secrets.token_hex(32)),
            role=UserRole.CLIENT,
            is_active=True,
            is_guest=True,
        )
        db.add(user)
        await db.flush()
    elif user.is_guest and not user.full_name:
        user.full_name = name

    token = secrets.token_urlsafe(32)
    end = start + timedelta(minutes=service.duration_minutes)
    booking = Booking(
        client_id=user.id,
        master_id=data.master_id,
        service_id=data.service_id,
        start_time=start,
        end_time=end,
        status=BookingStatus.PENDING,
        final_price=service.price,  # без лояльности/подписки для гостя
        guest_manage_token=token,
        guest_email=(data.email or "").strip().lower() or None,
    )
    db.add(booking)
    try:
        await commit_booking(db, booking)
    except SlotTakenError:
        raise HTTPException(status_code=409, detail="Этот слот только что заняли — выберите другое время")

    await notify_booking_created(db, booking)  # салон/мастер узнают о заявке
    # Гостю (если оставил email) — письмо со ссылкой отслеживания статуса.
    await send_guest_booking_email(
        db, booking, str(request.base_url),
        "Заявка на запись создана",
        "Мы приняли вашу заявку — салон скоро её подтвердит, и вы получите ещё одно "
        "письмо. Следить за статусом записи можно по кнопке ниже.",
    )

    # Значения ответа читаем до записи журнала: её commit сбрасывает состояние
    # объекта, и последующее обращение к booking.id уходит в ленивую подгрузку.
    booking_id, client_id = booking.id, booking.client_id
    await record_consent(
        db, document=ConsentDocument.PD_CONSENT, version=data.consent_version or "",
        source="guest_booking", user_id=client_id, phone=norm_phone, request=request,
    )

    return {"status": "pending", "booking_id": booking_id, "manage_token": token}


@router.post("/booking/{token}/cancel")
@limiter.limit("10/minute")
async def cancel_guest_booking(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    """Отмена гостевой брони по токену управления (без аккаунта)."""
    from app.services.notifications import notify_booking_cancelled

    booking = (await db.execute(
        select(Booking).where(Booking.guest_manage_token == token)
    )).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")
    if booking.status == BookingStatus.CANCELLED:
        return {"status": "cancelled"}
    if booking.status in (BookingStatus.COMPLETED, BookingStatus.NO_SHOW):
        raise HTTPException(status_code=400, detail="Эту запись уже нельзя отменить")

    booking.status = BookingStatus.CANCELLED
    await db.commit()
    await db.refresh(booking)
    await notify_booking_cancelled(db, booking)
    return {"status": "cancelled"}


async def _guest_booking(db: AsyncSession, token: str) -> Booking:
    """Бронь по токену управления или 404 — без сессии, ссылка и есть доступ."""
    booking = (await db.execute(
        select(Booking).where(Booking.guest_manage_token == token)
    )).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")
    return booking


@router.get("/booking/{token}/reschedule/slots")
@limiter.limit("60/minute")
async def guest_reschedule_slots(request: Request, token: str, date: str,
                                 db: AsyncSession = Depends(get_db)):
    """Свободные окна для переноса гостевой брони (та же механика, что у
    записи на странице салона)."""
    from app.services import booking_service as booking_svc

    booking = await _guest_booking(db, token)
    try:
        return await booking_svc.reschedule_slots(db, booking, date)
    except booking_svc.RescheduleError as err:
        raise HTTPException(status_code=err.status_code, detail=err.message)


@router.get("/booking/{token}/reschedule/quote")
@limiter.limit("60/minute")
async def guest_reschedule_quote(request: Request, token: str, start_time: datetime,
                                 db: AsyncSession = Depends(get_db)):
    """Итог переноса до подтверждения (цена могла измениться)."""
    from app.services import booking_service as booking_svc

    booking = await _guest_booking(db, token)
    try:
        quote = await booking_svc.quote_reschedule(db, booking, start_time)
    except booking_svc.RescheduleError as err:
        raise HTTPException(status_code=err.status_code, detail=err.message)
    return {
        "start_time": quote.start_time, "end_time": quote.end_time,
        "final_price": quote.final_price, "old_price": quote.old_price,
        "price_changed": quote.price_changed,
    }


class GuestReschedule(BaseModel):
    start_time: datetime


@router.post("/booking/{token}/reschedule")
@limiter.limit("10/minute")
async def reschedule_guest_booking(request: Request, token: str, data: GuestReschedule,
                                   db: AsyncSession = Depends(get_db)):
    """Перенос гостевой брони по токену: та же бронь, другое время."""
    from app.services import booking_service as booking_svc
    from app.services.notifications import notify_booking_rescheduled

    booking = await _guest_booking(db, token)
    try:
        old_start = await booking_svc.reschedule_booking(db, booking, data.start_time)
    except booking_svc.RescheduleError as err:
        raise HTTPException(status_code=err.status_code, detail=err.message)
    await notify_booking_rescheduled(db, booking, old_start)
    await send_guest_booking_email(
        db, booking, str(request.base_url),
        "Запись перенесена",
        f"Ваша запись перенесена на {booking.start_time.strftime('%d.%m.%Y в %H:%M')}. "
        "Следить за статусом записи можно по кнопке ниже.",
    )
    return {"status": booking.status.value,
            "start_time": booking.start_time.strftime("%Y-%m-%dT%H:%M"),
            "final_price": booking.final_price}
