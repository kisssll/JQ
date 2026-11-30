from datetime import datetime, date, time, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models.sport import (
    SportBooking,
    SportCoach,
    SportCoachSchedule,
    SportOrganization,
    SportScheduleClosure,
    SportTraining,
    SportTrainingException,
)


async def _coach_day(db: AsyncSession, coach_id: int, target_date: date):
    coach_row = (await db.execute(
        select(SportCoach, SportOrganization)
        .join(SportOrganization, SportOrganization.id == SportCoach.organization_id)
        .where(SportCoach.id == coach_id, SportCoach.is_active.is_(True), SportOrganization.is_published.is_(True))
    )).one_or_none()
    if coach_row is None:
        return None
    coach, organization = coach_row
    closure = await db.scalar(select(SportScheduleClosure.id).where(
        SportScheduleClosure.organization_id == organization.id,
        SportScheduleClosure.date == target_date,
        SportScheduleClosure.venue_id.is_(None),
        or_(SportScheduleClosure.coach_id == coach_id, SportScheduleClosure.coach_id.is_(None)),
    ).limit(1))
    if closure is not None:
        return None
    zone = (organization.payment_settings or {}).get("timezone", settings.DEFAULT_TIMEZONE)
    now = datetime.now(ZoneInfo(zone)).replace(tzinfo=None)
    cancelled = select(SportTrainingException.training_id).where(
        SportTrainingException.class_date == target_date, SportTrainingException.is_cancelled.is_(True),
    )
    groups = (await db.scalars(select(SportTraining).where(
        SportTraining.organization_id == organization.id,
        or_(SportTraining.coach_id == coach_id,
            (SportTraining.coach_id.is_(None)) & (SportTraining.coach == coach.name)),
        SportTraining.is_active.is_(True),
        SportTraining.id.not_in(cancelled),
        SportTraining.venue_id.is_(None) | SportTraining.venue_id.not_in(select(SportScheduleClosure.venue_id).where(
            SportScheduleClosure.organization_id == organization.id, SportScheduleClosure.date == target_date,
            SportScheduleClosure.venue_id.is_not(None),
            or_(SportScheduleClosure.coach_id == coach_id, SportScheduleClosure.coach_id.is_(None)),
        )),
    ))).all()
    weekday = (target_date.weekday() + 1) % 7
    return now, [(item.start_time, item.end_time) for item in groups if weekday in item.weekdays]


class SportSlotTakenError(Exception):
    """Слот уже занят другой записью."""
    pass


class SportBookingService:
    @staticmethod
    async def get_coach_available_slots(
        db: AsyncSession,
        coach_id: int,
        target_date: date,
        duration_minutes: int = 60,
        service_id: int | None = None,
    ) -> List[str]:
        """
        Вычисляет свободные слоты тренера на target_date.
        Тренер сам определяет статичные окна (SportCoachSchedule) по дням недели.
        """
        day = await _coach_day(db, coach_id, target_date)
        if day is None:
            return []
        now, group_intervals = day

        weekday = target_date.weekday()  # 0=Monday ... 6=Sunday
        schedules = (
            await db.execute(
                select(SportCoachSchedule).where(
                    SportCoachSchedule.coach_id == coach_id,
                    SportCoachSchedule.day_of_week == weekday,
                    SportCoachSchedule.window_date.is_(None),
                    SportCoachSchedule.is_active.is_(True),
                )
            )
        ).scalars().all()

        dated = (await db.scalars(select(SportCoachSchedule).where(
            SportCoachSchedule.coach_id == coach_id, SportCoachSchedule.window_date == target_date,
            SportCoachSchedule.is_active.is_(True),
        ))).all()
        dated_slots = []
        for entry in dated:
            if service_id == entry.service_id and await SportBookingService.is_slot_available(
                db, coach_id, datetime.combine(target_date, entry.start_time), duration_minutes, service_id=service_id,
            ):
                dated_slots.append(entry.start_time.strftime("%H:%M"))

        # Загружаем существующие активные брони на этот день у тренера
        day_start = datetime.combine(target_date, time.min)
        day_end = datetime.combine(target_date, time.max)

        existing_bookings = (
            await db.execute(
                select(SportBooking).where(
                    SportBooking.coach_id == coach_id,
                    SportBooking.status.in_(["pending", "confirmed"]),
                    SportBooking.start_time.is_not(None),
                    SportBooking.start_time >= day_start,
                    SportBooking.start_time <= day_end,
                )
            )
        ).scalars().all()

        slots: List[str] = list(dated_slots)

        for sched in schedules:
            current_dt = datetime.combine(target_date, sched.start_time)
            end_dt = datetime.combine(target_date, sched.end_time)
            slot_step = timedelta(minutes=sched.slot_duration_minutes)
            break_step = timedelta(minutes=sched.break_minutes)
            needed_dur = timedelta(minutes=duration_minutes)

            while current_dt + needed_dur <= end_dt:
                slot_end = current_dt + needed_dur

                # Пропускаем слоты в прошлом
                if current_dt > now:
                    # Проверяем пересечение с существующими записями
                    has_conflict = any(current_dt.time() < end and slot_end.time() > start for start, end in group_intervals)
                    for b in existing_bookings:
                        if b.start_time and b.end_time:
                            # Пересечение интервалов: max(start1, start2) < min(end1, end2)
                            if max(current_dt, b.start_time) < min(slot_end, b.end_time):
                                has_conflict = True
                                break
                    if not has_conflict and not any(current_dt.time() < row.end_time and slot_end.time() > row.start_time for row in dated):
                        slots.append(current_dt.strftime("%H:%M"))

                # Шаг следующего слота = длительность + перерыв тренера
                current_dt += slot_step + break_step

        return sorted(list(set(slots)))

    @staticmethod
    async def is_slot_available(
        db: AsyncSession,
        coach_id: int,
        start_time: datetime,
        duration_minutes: int,
        exclude_booking_id: Optional[int] = None,
        service_id: int | None = None,
    ) -> bool:
        """Проверяет, свободен ли конкретный слот у тренера."""
        target_date = start_time.date()

        day = await _coach_day(db, coach_id, target_date)
        if day is None or start_time <= day[0]:
            return False
        _, group_intervals = day

        weekday = target_date.weekday()
        slot_time = start_time.time()
        end_time = start_time + timedelta(minutes=duration_minutes)
        slot_end_time = end_time.time()
        if end_time.date() != target_date or any(slot_time < end and slot_end_time > start for start, end in group_intervals):
            return False

        # 1. Проверяем, что попадает в график тренера
        schedules = (
            await db.execute(
                select(SportCoachSchedule).where(
                    SportCoachSchedule.coach_id == coach_id,
                    SportCoachSchedule.day_of_week == weekday,
                    SportCoachSchedule.window_date.is_(None),
                    SportCoachSchedule.is_active.is_(True),
                )
            )
        ).scalars().all()

        within_schedule = False
        for sched in schedules:
            if sched.start_time <= slot_time and slot_end_time <= sched.end_time:
                within_schedule = True
                break

        reserved = (await db.scalars(select(SportCoachSchedule).where(
            SportCoachSchedule.coach_id == coach_id, SportCoachSchedule.window_date == target_date,
            SportCoachSchedule.is_active.is_(True), SportCoachSchedule.start_time < slot_end_time,
            SportCoachSchedule.end_time > slot_time,
        ))).all()
        if reserved:
            within_schedule = len(reserved) == 1 and reserved[0].service_id == service_id and reserved[0].start_time == slot_time
            within_schedule = within_schedule and slot_end_time <= reserved[0].end_time
            if within_schedule and reserved[0].venue_id is not None:
                closed = await db.scalar(select(SportScheduleClosure.id).where(
                    SportScheduleClosure.date == target_date, SportScheduleClosure.venue_id == reserved[0].venue_id,
                    or_(SportScheduleClosure.coach_id == coach_id, SportScheduleClosure.coach_id.is_(None)),
                ).limit(1))
                within_schedule = closed is None
        if not within_schedule:
            return False

        # 2. Проверяем пересечения с другими бронями
        query = select(SportBooking).where(
            SportBooking.coach_id == coach_id,
            SportBooking.status.in_(["pending", "confirmed"]),
            SportBooking.start_time.is_not(None),
            SportBooking.end_time.is_not(None),
            # Пересечение: max(start, b.start) < min(end, b.end) <=> (b.start < end) AND (b.end > start)
            SportBooking.start_time < end_time,
            SportBooking.end_time > start_time,
        )
        if exclude_booking_id:
            query = query.where(SportBooking.id != exclude_booking_id)

        conflict = await db.scalar(query.limit(1))
        return conflict is None


async def commit_sport_booking(db: AsyncSession, booking: SportBooking) -> None:
    """Атомарная фиксация брони в спортзале с обработкой конфликтов."""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise SportSlotTakenError("Это время только что заняли — выберите другое.")
    await db.refresh(booking)
