"""Transactional coach notifications and delivery through the existing worker."""

from datetime import datetime, timezone
from urllib.parse import quote, urlencode

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.models import User
from app.models.sport import SportBooking, SportCoach, SportCoachNotification, SportOrganization, SportTraining

EVENTS = {
    "created": "Новая заявка",
    "confirmed": "Запись подтверждена",
    "rescheduled": "Запись перенесена",
    "cancelled": "Запись отменена",
}


async def stage_sport_notification(
    db: AsyncSession, organization: SportOrganization, booking: SportBooking, event: str,
    training: SportTraining | None = None,
    *, client_only: bool = False,
) -> None:
    if booking.requested_date is None:
        return
    if training is None and booking.training_id:
        training = await db.get(SportTraining, booking.training_id)
    coach_id = training.coach_id if training else booking.coach_id
    if coach_id is None:
        return
    query = urlencode({"date": booking.requested_date, "training": training.code if training else "", "booking": booking.id})
    start = booking.start_time.time() if booking.start_time else training.start_time if training else None
    text = " · ".join(part for part in (
        EVENTS[event], booking.requested_date.strftime("%d.%m.%Y"),
        start.strftime("%H:%M") if start else "", booking.requested_discipline, booking.requested_gym,
    ) if part)
    db.add(SportCoachNotification(
        organization_id=organization.id, coach_id=coach_id, booking_id=booking.id,
        event=event, class_date=booking.requested_date, text=text, client_only=client_only,
        path=f"/sport/{quote(organization.slug)}/account" if client_only else f"/sport/{quote(organization.slug)}/admin?{query}",
    ))


async def dispatch_sport_notifications(ctx: dict) -> None:
    from app.services.notify_channel import enqueue_message, resolve_channel
    from app.services.vk_community import Audience

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(SportCoachNotification, User)
            .join(SportCoach, SportCoach.id == SportCoachNotification.coach_id)
            .join(SportBooking, SportBooking.id == SportCoachNotification.booking_id)
            .outerjoin(User, User.id == case((SportCoachNotification.client_only, SportBooking.client_id), else_=SportCoach.user_id))
            .where(SportCoachNotification.queued_at.is_(None))
            .order_by(SportCoachNotification.id).limit(100)
            .with_for_update(of=SportCoachNotification, skip_locked=True)
        )).all()
        for event, user in rows:
            audience = Audience.CLIENT if event.client_only else Audience.BUSINESS
            channel, address = resolve_channel(user, audience)
            if address is not None:
                await enqueue_message(
                    ctx["redis"], channel, address,
                    f"{event.text}\n{settings.PUBLIC_BASE_URL.rstrip('/')}{event.path}",
                    audience=audience, subject="Руми Спорт", _job_id=f"sport-coach-event:{event.id}",
                )
            event.queued_at = datetime.now(timezone.utc)
        await db.commit()
