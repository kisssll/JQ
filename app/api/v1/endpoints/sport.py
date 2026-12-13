import csv
from html import escape
import io
import json
import secrets
import re
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, Optional
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import Date, Numeric, String, Time, case, cast, delete, exists, func, literal, or_, select, true, union_all, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.core.limiter import limiter
from app.core.security import get_password_hash
from app.db.session import get_db
from app.models.models import AdminAudit, ConsentDocument, User, UserRole
from app.models.sport import (
    SPORT_ADMIN_PERMISSIONS,
    SPORT_MANAGER_PERMISSIONS,
    SPORT_OWNER_PERMISSIONS,
    SPORT_PERMISSION_KEYS,
    SportBooking, SportBookingEvent,
    SportClientMembership,
    SportCoach,
    SportCoachNotification,
    SportCoachPayroll,
    SportCoachSchedule,
    SportGalleryImage,
    SportGiftOrder,
    SportGymMember,
    SportDiscipline,
    SportMembershipPlan,
    SportOrganization,
    SportOrderRequest,
    SportParticipant,
    SportPayment,
    SportPromotion,
    SportReview,
    SportScheduleClosure,
    SportService,
    SportTraining,
    SportTrainingException,
    SportVenue,
)
from app.schemas.sport import (
    SportBookingCreate,
    SportBookingReschedule,
    SportCoachBookingCreate,
    SportCoachPayrollUpdate,
    SportCoachScheduleUpdate,
    SportDatedCoachWindow,
    SportDatedWindowName,
    SportDisciplineCreate,
    SportGalleryCreate,
    SportOrganizationResponse,
    SportPanelMenuUpdate,
    SportPanelSettings,
    SportPaymentSettings,
    SportProrationPreview,
    SportMembershipCheckout,
    SportParticipantInput,
    SportClientProfileUpdate,
    SportManualClientInput,
    SportClientFollowupInput,
    SportPlanCreate,
    SportProfileUpdate,
    SportReviewCreate,
    SportReviewReply,
    SportScheduleClosureCreate,
    SportScheduleUpdate,
    SportScheduleResponse,
    SportServiceCreate,
    SportStaffInvite,
    SportTrainingResponse,
    SportVenueCreate,
    SportVenuePhotosUpdate,
)
from app.schemas.user import try_normalize_phone
from app.services.consent_service import record_consent
from app.services.sport_clock import sport_club_timezone
from app.services.sport_promotions import PromotionTerms, discount_parts, promotion_state
from app.services.sport_membership_pricing import membership_checkout_parts
from app.services.sport_report_pdf import table_pdf
from app.services.sport_report_xlsx import payment_workbook


def _sport_table_export(kind, title, rows):
    headers = {"Cache-Control": "private, no-store"}
    if kind == "xlsx":
        headers["Content-Disposition"] = 'attachment; filename="sport-report.xlsx"'
        return Response(payment_workbook(rows, title), headers=headers,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if kind == "pdf":
        headers["Content-Disposition"] = 'attachment; filename="sport-report.pdf"'
        return Response(table_pdf(title, rows), media_type="application/pdf", headers=headers)
    columns, *data = rows
    head = "".join(f"<th>{escape(str(value))}</th>" for value in columns)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(value) if value is not None else '')}</td>" for value in row) + "</tr>" for row in data)
    return Response(
        f"""<!doctype html><html lang="ru"><meta charset="utf-8"><title>{title}</title>
        <style>@page {{size:A4 landscape;margin:12mm}} body{{font:13px Arial,sans-serif}} table{{width:100%;border-collapse:collapse;table-layout:fixed}}
        td,th{{border:1px solid currentColor;padding:5px;text-align:left;overflow-wrap:anywhere;white-space:pre-wrap}}
        thead{{display:table-header-group}} tr{{break-inside:avoid}} @media print{{button{{display:none}}}}</style>
        <h1>{title}</h1><p>Строк: {len(data)}</p><button onclick="window.print()">Печать / Сохранить PDF</button>
        <table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></html>""",
        headers=headers, media_type="text/html")
from app.services.sparta_documents import training_agreements
from app.services.sport_notifications import stage_sport_notification
from app.services.uploads import UploadError, delete_stored, save_image, save_sport_document
from app.web.auth import get_current_user_from_cookie
from app.web.pages.legal import LEGAL_VERSION

router = APIRouter()

_SPORT_ROLE_PERMISSIONS = {
    "owner": SPORT_OWNER_PERMISSIONS,
    "manager": SPORT_MANAGER_PERMISSIONS,
    "admin": SPORT_ADMIN_PERMISSIONS,
}
_SPORT_STAFF_PERMISSIONS = {
    "owner": "manage_owners", "manager": "manage_managers",
    "admin": "manage_admins", "trainer": "manage_coaches",
}


def _sport_permissions(member: SportGymMember | None) -> dict[str, bool]:
    if member is None:
        return dict.fromkeys(SPORT_PERMISSION_KEYS, False)
    if member.is_creator:
        return dict(SPORT_OWNER_PERMISSIONS)
    stored = member.permissions or {}
    defaults = _SPORT_ROLE_PERMISSIONS[member.role]
    defaults = {
        **defaults,
        **{key: stored.get("view_finances", defaults[key]) for key in ("confirm_payments", "issue_memberships")},
    }
    return {key: stored.get(key, defaults[key]) is True for key in SPORT_PERMISSION_KEYS}


def _can_sport(member: SportGymMember | None, key: str) -> bool:
    return _sport_permissions(member)[key]


def _can_assign_sport_permissions(member: SportGymMember | None) -> bool:
    return member is not None and (member.is_creator or member.role == "owner")


def _can_manage_sport_member(actor: SportGymMember, target: SportGymMember) -> bool:
    if target.is_creator:
        return actor.id == target.id
    if _can_assign_sport_permissions(actor):
        return True
    actor_permissions = _sport_permissions(actor)
    return target.role != "owner" and all(
        not allowed or actor_permissions[key] for key, allowed in _sport_permissions(target).items()
    )


def _organization_response(organization: SportOrganization) -> SportOrganizationResponse:
    return SportOrganizationResponse.model_validate(organization, from_attributes=True)


def _sport_venue_photos(venue: SportVenue, slug: str) -> list[str]:
    if venue.photo_urls is not None:
        return list(venue.photo_urls)
    original = [venue.photo_url] if venue.photo_url else []
    if slug != "sparta":
        return original
    for marker, prefix, count, cover in (("Иркутский", "irk", 5, 3), ("Фрунзе", "fr", 4, 1), ("Учебная", "ssmu", 5, 2)):
        if marker not in venue.address:
            continue
        root = f"/photos/gyms/{prefix}-club-"
        photos = [f"{root}{index}.jpg" for index in range(1, count + 1)] + [f"{root}exterior.jpg"]
        preferred = venue.photo_url if venue.photo_url and venue.photo_url != f"{root}1.jpg" else f"{root}{cover}.jpg"
        return list(dict.fromkeys([preferred, *photos]))
    return original


def _sport_booking_time(booking: SportBooking, training: SportTraining | None) -> str:
    if booking.start_time:
        return booking.start_time.strftime("%H:%M")
    return training.start_time.strftime("%H:%M") if training else ""


def _sport_staff_card(staff: SportCoach | SportGymMember, phone: str | None, name: str | None = None) -> dict:
    common = {"id": staff.id, "phone": staff.contact_phone or phone or "",
              "hasAccount": staff.user_id is not None,
              "photo": staff.photo_url, "about": staff.bio or ""}
    if isinstance(staff, SportCoach):
        return {**common, "name": staff.name, "role": "trainer", "title": staff.role,
                "experience": staff.experience, "tags": staff.tags, "individualContact": staff.individual_contact}
    return {**common, "name": staff.display_name or name or phone, "role": staff.role,
            "permissions": _sport_permissions(staff), "isCreator": staff.is_creator}


async def _sport_booking_replay(
    db: AsyncSession, organization: SportOrganization, key: str | None, phone: str, *, individual: bool,
) -> SportBooking | None:
    if key is None:
        return None
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"sport-booking:{organization.id}:{key}", 0))))
    row = (await db.execute(select(SportBooking, User.phone).join(User, User.id == SportBooking.client_id).where(
        SportBooking.organization_id == organization.id, SportBooking.request_key == key,
    ))).one_or_none()
    if row is None:
        return None
    booking, stored_phone = row
    if stored_phone != phone or (booking.kind == "individual") != individual:
        raise HTTPException(409, "Эта форма уже была отправлена")
    return booking


async def _sport_participant(
    db: AsyncSession, organization: SportOrganization, user: User, kind: str, name: str, age: int | None,
    *, manual_contact_name: str | None = None, child_key: UUID | None = None,
) -> int:
    identity = "self" if kind == "self" else f"child:{name.strip().lower()}"
    if kind == "child" and child_key is not None:
        identity = f"athlete:{child_key}"
    statement = pg_insert(SportParticipant).values(
        organization_id=organization.id, user_id=user.id, identity_key=identity,
        kind=kind, name=name, age=age, manual_contact_name=manual_contact_name,
    )
    return (await db.execute(statement.on_conflict_do_update(
        constraint="uq_sport_participant_identity",
        set_={"identity_key": statement.excluded.identity_key},
    ).returning(SportParticipant.id))).scalar_one()


def _sport_plan_kind(plan: SportMembershipPlan) -> str:
    return plan.booking_kind or (plan.code if plan.code in {"trial", "individual"} else "group")


def _sport_plan_monthly(plan: SportMembershipPlan) -> bool:
    return plan.monthly if plan.monthly is not None else "месяц" in plan.unit.lower()


def _sport_payment_settings(organization: SportOrganization) -> dict:
    config = {"method": "club", "timezone": settings.DEFAULT_TIMEZONE, **(organization.payment_settings or {})}
    if not config.get("methods"):
        config["methods"] = {"club": ["cash", "card"], "qr": ["qr"], "link": ["link"]}.get(config["method"], ["cash"])
    if organization.slug == "sparta" and not config.get("custom_proration"):
        if config.get("proration_method") == "weekly" and config.get("proration_start_day") != 11:
            bands = sorted((band for band in config["proration_bands"] if band["end"] >= 11),
                           key=lambda band: band["start"])
            config["proration_bands"] = [{**bands[0], "start": 11}, *bands[1:]]
        config.update(include_next_month=True, proration_start_day=11)
        config["proration_method"] = config.get("proration_method") or "daily"
    if organization.slug == "sparta":
        config.setdefault("due_day", 5)
    return config


def _can_adjust_sport_payment(member: SportGymMember | None, club: SportOrganization) -> bool:
    return bool(club.slug == "sparta" and member and (member.is_creator or member.role in {"owner", "admin"})
                and _can_sport(member, "view_finances") and _can_sport(member, "confirm_payments"))


def _sport_payment_adjustment_part(payment: SportPayment, plan: SportMembershipPlan | None) -> dict | None:
    parts = payment.period_parts or {}
    part = parts.get(payment.month)
    if (payment.status != "pending" or payment.review_requested_at is not None
            or payment.paid_at is not None or not payment.membership_id or payment.booking_id
            or not plan or not _sport_plan_monthly(plan) or _sport_plan_kind(plan) != "group"
            or len(parts) != 1 or not part or part.get("promotion")):
        return None
    return part


def _sport_payment_card(payment: SportPayment, organization: SportOrganization) -> dict:
    local_tz = sport_club_timezone(organization)
    today = datetime.now(local_tz).date()
    return {
        "id": str(payment.id), "name": payment.member_name, "plan": payment.plan_name,
        "amount": float(payment.amount), "reviewRequestedAt": payment.review_requested_at, "date": payment.payment_date.isoformat(), "month": payment.month,
        "orderNumber": f"SPORT-{payment.id}",
        "paidAt": payment.paid_at.astimezone(local_tz).date().isoformat() if payment.paid_at else "",
        "dueDate": payment.due_date,
        "validUntil": payment.valid_until,
        "parts": _sport_checkout_parts_payload(payment.period_parts or {}),
        "overdue": payment.status == "pending" and payment.due_date is not None and payment.due_date < today,
        "status": payment.status, "method": payment.method, "membershipId": payment.membership_id,
    }


async def _organization(db: AsyncSession, slug: str, *, published_only: bool = True):
    statement = select(SportOrganization).where(SportOrganization.slug == slug, SportOrganization.order_access())
    if published_only:
        statement = statement.where(SportOrganization.is_published.is_(True))
    return (await db.execute(statement)).scalar_one_or_none()


async def _gym_access(request: Request, db: AsyncSession, organization_id: int):
    from app.web.auth import get_current_user_from_cookie

    user = await get_current_user_from_cookie(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Войдите в аккаунт")
    membership = (
        await db.execute(
            select(SportGymMember).where(
                SportGymMember.organization_id == organization_id,
                SportGymMember.user_id == user.id,
                SportGymMember.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    coach = (
        await db.execute(
            select(SportCoach).where(
                SportCoach.organization_id == organization_id,
                SportCoach.user_id == user.id,
                SportCoach.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if membership is None and coach is None and (user.has_role(UserRole.ADMIN) or getattr(user, "is_admin", False)):
        membership = SportGymMember(
            organization_id=organization_id,
            user_id=user.id,
            role="owner",
            permissions=dict(SPORT_OWNER_PERMISSIONS),
            is_creator=True,
            is_active=True,
        )
    return user, membership, coach


async def _visible_organization(request: Request, db: AsyncSession, slug: str):
    organization = await _organization(db, slug, published_only=False)
    if organization is None or organization.is_published:
        return organization
    from app.web.auth import get_current_user_from_cookie

    user = await get_current_user_from_cookie(request, db)
    if user is None:
        return None
    member = await db.scalar(
        select(SportGymMember.id).where(
            SportGymMember.organization_id == organization.id,
            SportGymMember.user_id == user.id,
            SportGymMember.is_active.is_(True),
        )
    )
    coach = await db.scalar(
        select(SportCoach.id).where(
            SportCoach.organization_id == organization.id,
            SportCoach.user_id == user.id,
            SportCoach.is_active.is_(True),
        )
    )
    return organization if member is not None or coach is not None else None


@router.get("/organizations", response_model=list[SportOrganizationResponse])
async def list_sport_organizations(db: AsyncSession = Depends(get_db)):
    organizations = (
        await db.execute(
            select(SportOrganization)
            .where(SportOrganization.is_published.is_(True), SportOrganization.order_access())
            .order_by(SportOrganization.sort_order, SportOrganization.name)
        )
    ).scalars().all()
    return [_organization_response(item) for item in organizations]


@router.get("/organizations/{slug}", response_model=SportOrganizationResponse)
async def get_sport_organization(slug: str, db: AsyncSession = Depends(get_db)):
    organization = (
        await db.execute(
            select(SportOrganization).where(
                SportOrganization.slug == slug,
                SportOrganization.is_published.is_(True), SportOrganization.order_access(),
            )
        )
    ).scalar_one_or_none()
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    return _organization_response(organization)


@router.get("/organizations/{slug}/schedule", response_model=SportScheduleResponse)
async def get_sport_schedule(
    slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    organization = await _visible_organization(request, db, slug)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    trainings = (
        await db.execute(
            select(SportTraining)
            .where(
                SportTraining.organization_id == organization.id,
                SportTraining.is_active.is_(True),
            )
            .order_by(SportTraining.start_time, SportTraining.code)
        )
    ).scalars().all()
    today = datetime.now(sport_club_timezone(organization)).date()
    exceptions = (
        await db.execute(
            select(SportTrainingException, SportTraining.code)
            .join(SportTraining, SportTraining.id == SportTrainingException.training_id)
            .where(
                SportTraining.organization_id == organization.id,
                SportTrainingException.is_cancelled.is_(True),
                SportTrainingException.class_date >= today,
                SportTrainingException.class_date <= today + timedelta(days=14),
            )
        )
    ).all()
    closures = (await db.execute(select(SportScheduleClosure).where(
        SportScheduleClosure.organization_id == organization.id,
        SportScheduleClosure.date >= today,
        SportScheduleClosure.date <= today + timedelta(days=14),
    ))).scalars().all()
    closure_coaches = {item.id: item.name for item in (await db.execute(select(SportCoach).where(
        SportCoach.organization_id == organization.id,
    ))).scalars().all()}
    coach_name_counts = Counter(closure_coaches.values())
    unique_names = {name: coach_id for coach_id, name in closure_coaches.items() if coach_name_counts[name] == 1}
    closed_slots = {
        f"{closed.date}:{training.code}": False
        for closed in closures for training in trainings
        if (closed.coach_id is None or closed.coach_id == (training.coach_id or unique_names.get(training.coach)))
        and (closed.venue_id is None or closed.venue_id == training.venue_id)
    }
    return SportScheduleResponse(
        organization=_organization_response(organization),
        trainings=[
            SportTrainingResponse(
                id=item.code,
                days=item.weekdays,
                time=item.start_time.strftime("%H:%M"),
                end=item.end_time.strftime("%H:%M"),
                coach=item.coach,
                gym=item.gym,
                discipline=item.discipline,
                active=item.is_active,
                color=item.color,
                acceptsTrials=item.accepts_trials,
            )
            for item in trainings
        ],
        exceptions={**closed_slots, **{
            f"{item.class_date}:{code}": False
            for item, code in exceptions
        }},
    )


@router.get("/organizations/{slug}/catalog")
async def get_sport_catalog(
    slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    organization = await _visible_organization(request, db, slug)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    venues = (await db.execute(
        select(SportVenue).where(
            SportVenue.organization_id == organization.id,
            SportVenue.is_active.is_(True),
        ).order_by(SportVenue.sort_order, SportVenue.id)
    )).scalars().all()
    coaches = (await db.execute(
        select(SportCoach).where(
            SportCoach.organization_id == organization.id,
            SportCoach.is_active.is_(True),
        ).order_by(SportCoach.sort_order, SportCoach.id)
    )).scalars().all()
    disciplines = (await db.execute(
        select(SportDiscipline).where(
            SportDiscipline.organization_id == organization.id,
            SportDiscipline.is_active.is_(True),
        ).order_by(SportDiscipline.sort_order, SportDiscipline.id)
    )).scalars().all()
    plans = (await db.execute(
        select(SportMembershipPlan).where(
            SportMembershipPlan.organization_id == organization.id,
            SportMembershipPlan.is_active.is_(True),
        ).order_by(SportMembershipPlan.sort_order, SportMembershipPlan.id)
    )).scalars().all()
    gallery = (await db.execute(
        select(SportGalleryImage).where(
            SportGalleryImage.organization_id == organization.id,
            SportGalleryImage.is_active.is_(True),
        ).order_by(SportGalleryImage.sort_order, SportGalleryImage.id)
    )).scalars().all()
    schedule = await get_sport_schedule(slug, request, db)
    return {
        "documents": [row for row in organization.site_documents or [] if row.get("published", True)],
        "agreements": training_agreements(organization.training_agreements, use_sparta_defaults=slug == "sparta"),
        "organization": {
            "slug": organization.slug,
            "name": organization.name,
            "city": organization.city,
            "description": organization.description,
            "logo_url": organization.logo_url,
            "address": organization.address,
            "phone": organization.phone,
            "email": organization.email,
            "cover_url": organization.cover_url,
            "vk_url": organization.vk_url,
            "telegram_url": organization.telegram_url,
            "allow_time_requests": organization.allow_time_requests,
            "track_attendance": organization.track_attendance,
            "panel_settings": organization.panel_settings,
            **({"partners": organization.partners or []} if slug == "sparta" else {}),
        },
        "venues": [
            {"id": str(item.id), "name": item.name, "address": item.address,
             "note": item.description, "hours": item.hours, "photo": photos[0] if photos else None, "photos": photos}
            for item in venues for photos in [_sport_venue_photos(item, slug)]
        ],
        "coaches": [
            {"id": item.id, "name": item.name, "role": item.role, "tags": item.tags,
             "exp": item.experience, "about": item.bio, "photo": item.photo_url}
            for item in coaches
        ],
        "disciplines": [
            {"key": item.name, "name": item.name, "text": item.description, "level": item.level, "photo": item.photo_url}
            for item in disciplines
        ],
        "plans": [
            {"id": item.code, "name": item.name, "price": item.price, "unit": item.unit,
             "items": item.items, "featured": item.featured, "booking_kind": _sport_plan_kind(item), "monthly": _sport_plan_monthly(item), "service_ids": item.service_ids, "checkout_settings": item.checkout_settings}
            for item in plans
        ],
        "gallery": [
            {"id": item.id, "src": item.image_url, "alt": item.alt_text, "caption": item.caption}
            for item in gallery
        ],
        "trainings": [
            item.model_dump() for item in schedule.trainings
        ],
        "exceptions": schedule.exceptions,
    }


@router.get("/organizations/{slug}/account")
async def get_sport_account(
    request: Request,
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    from app.web.auth import get_current_user_from_cookie

    organization = await _organization(db, slug)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    user = await get_current_user_from_cookie(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Войдите, чтобы увидеть историю заявок")
    booking_rows = (await db.execute(
        select(SportBooking, SportTraining, SportCoach.name, case((SportCoach.individual_contact & SportCoach.is_active &
               (SportCoach.organization_id == organization.id) & (SportBooking.kind == "individual") &
               (SportBooking.status != "cancelled"), SportCoach.contact_phone)))
        .outerjoin(SportTraining, SportTraining.id == SportBooking.training_id)
        .outerjoin(SportCoach, SportCoach.id == SportBooking.coach_id)
        .where(
            SportBooking.organization_id == organization.id,
            SportBooking.client_id == user.id,
        ).order_by(SportBooking.created_at.desc())
    )).all()
    participants = (await db.scalars(select(SportParticipant).where(
        SportParticipant.organization_id == organization.id, SportParticipant.user_id == user.id,
    ).order_by(SportParticipant.kind.desc(), SportParticipant.name, SportParticipant.id))).all()
    today = datetime.now(sport_club_timezone(organization)).date()
    memberships = (await db.execute(
        select(SportClientMembership, SportPayment, SportTraining, SportMembershipPlan.code, case(
            (SportPayment.status.is_distinct_from("paid"), "inactive"),
            (SportClientMembership.starts_on > today, "upcoming"),
            (_sport_membership_is_active(today), "active"),
            (SportClientMembership.ends_on < today, "expired"),
            else_="undated",
        ))
        .join(SportParticipant, SportParticipant.id == SportClientMembership.participant_id)
        .outerjoin(SportPayment, SportPayment.membership_id == SportClientMembership.id)
        .outerjoin(SportTraining, SportTraining.id == SportClientMembership.training_id)
        .outerjoin(SportMembershipPlan, SportMembershipPlan.id == SportClientMembership.plan_id)
        .where(SportParticipant.organization_id == organization.id, SportParticipant.user_id == user.id)
        .order_by(SportClientMembership.starts_on.desc(), SportClientMembership.id.desc())
    )).all()
    paid_lessons = Counter()
    for membership, payment, _, _, _ in memberships:
        if payment and payment.status == "paid":
            paid_lessons[membership.participant_id] += (payment.period_parts or {}).get(today.strftime("%Y-%m"), {}).get("lessons", 0)
    return {
        "paidLessons": dict(paid_lessons),
        "asOf": today,
        "profile": {"name": user.full_name or "", "phone": user.phone},
        "participants": [{"id": item.id, "name": item.name, "kind": item.kind, "age": item.age,
                          **({key: getattr(item, key) for key in ("height_cm", "weight_kg") if getattr(item, key) is not None})} for item in participants],
        "paymentSettings": _sport_payment_settings(organization),
        "memberships": [{
            "id": item.id, "participantId": item.participant_id, "club": organization.name,
            "plan": item.plan_name, "startsOn": item.starts_on, "endsOn": item.ends_on,
            "planCode": plan_code, "membershipStatus": membership_status,
            "payment": _sport_payment_card(payment, organization) if payment else None,
            "group": {
                "id": training.code, "days": training.weekdays,
                "time": training.start_time.strftime("%H:%M"), "end": training.end_time.strftime("%H:%M"),
                "coach": training.coach, "gym": training.gym, "discipline": training.discipline, "active": training.is_active,
            } if training else None,
        } for item, payment, training, plan_code, membership_status in memberships],
        "bookings": [
            {
                "id": str(item.id),
                "name": item.contact_name,
                "phone": user.phone,
                "email": item.contact_email,
                "experience": item.experience,
                "discipline": item.requested_discipline,
                "gym": item.requested_gym,
                "date": item.requested_date.isoformat() if item.requested_date else "",
                "time": _sport_booking_time(item, training),
                "status": "new" if item.status == "pending" else item.status,
                "kind": item.kind, "participantId": item.participant_id, "plan": item.selected_plan, "cancelledBy": item.cancelled_by, "cancellationReason": item.cancellation_reason,
                "participant": item.participant,
                "childName": item.child_name,
                "childAge": str(item.child_age) if item.child_age is not None else "",
                "coach": training.coach if training else coach_name or "",
                **({"coachContact": contact} if contact else {}),
                "sessionId": training.code if training else "",
            }
            for item, training, coach_name, contact in booking_rows
        ]
    }


async def require_sport_management_access(request: Request, db: AsyncSession, slug: str):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    user, membership, coach = await _gym_access(request, db, organization.id)
    if membership is None and coach is None:
        raise HTTPException(status_code=403, detail="Нет доступа к кабинету этого клуба")
    return organization, user, membership, coach


@router.get("/organizations/{slug}/manage")
async def get_sport_management(
    request: Request,
    slug: str,
    include_payments: bool = True,
    include_hidden_plans: bool = False,
    db: AsyncSession = Depends(get_db),
):
    organization, user, membership, coach = await require_sport_management_access(request, db, slug)
    permissions = _sport_permissions(membership)
    can_assign_permissions = _can_assign_sport_permissions(membership)
    if membership is not None:
        bookings_query = select(SportBooking).where(
            SportBooking.organization_id == organization.id
        )
        payments_query = select(SportPayment).where(
            SportPayment.organization_id == organization.id
        )
    else:
        training_ids = select(SportTraining.id).where(
            SportTraining.organization_id == organization.id,
            SportTraining.coach_id == coach.id,
        )
        bookings_query = select(SportBooking).where(
            SportBooking.organization_id == organization.id,
            or_(
                SportBooking.training_id.in_(training_ids),
                (SportBooking.training_id.is_(None)) & (SportBooking.coach_id == coach.id),
            ),
        )
        payments_query = select(SportPayment).where(False)
    if membership is not None and not permissions["manage_bookings"]:
        bookings_query = bookings_query.where(False)
    if not permissions["view_finances"]:
        payments_query = payments_query.where(False)

    bookings = (await db.execute(
        bookings_query.order_by(SportBooking.created_at.desc(), SportBooking.id.desc())
    )).scalars().all()
    scoped_bookings = bookings_query.subquery()
    pending = scoped_bookings.c.status.in_(["pending", "new"])
    needs_time = pending & scoped_bookings.c.requested_date.is_(None)
    if organization.slug == "sparta":
        needs_time &= scoped_bookings.c.kind == "Пробное"
    counts = (await db.execute(select(
        func.count().filter(pending),
        func.count().filter(needs_time),
        func.count().filter(pending, scoped_bookings.c.kind == "Пробное"),
    ).select_from(scoped_bookings))).one()
    club_today = datetime.now(sport_club_timezone(organization)).date()
    attention = {"unmarked": 0, "unconverted": 0, "renewals": 0}
    if permissions["manage_bookings"] and organization.track_attendance:
        open_occurrences = select(
            scoped_bookings.c.training_id, scoped_bookings.c.requested_date,
            case((scoped_bookings.c.training_id.is_(None), scoped_bookings.c.id), else_=None).label("individual"),
        ).where(
            scoped_bookings.c.requested_date <= club_today,
            scoped_bookings.c.status.in_(["pending", "new", "confirmed"]),
        ).distinct().subquery()
        attention["unmarked"] = await db.scalar(select(func.count()).select_from(open_occurrences))
    if permissions["view_finances"]:
        m = SportClientMembership
        attention["renewals"] = await db.scalar(
            select(func.count()).select_from(m)
            .join(SportParticipant, SportParticipant.id == m.participant_id).where(
                SportParticipant.organization_id == organization.id,
                _sport_membership_expires_soon(club_today),
            )
        )
        if permissions["manage_bookings"] and organization.track_attendance:
            prospects = _sport_trial_followups(organization, club_today - timedelta(days=29), club_today)
            attention["unconverted"] = await db.scalar(select(func.count()).select_from(prospects.subquery()))
    phones_by_user = {}
    if bookings:
        phones_by_user = dict((await db.execute(
            select(User.id, User.phone).where(
                User.id.in_({item.client_id for item in bookings})
            )
        )).all())
    trainings_by_id = {}
    if bookings:
        training_ids = {item.training_id for item in bookings if item.training_id is not None}
        if training_ids:
            trainings_by_id = {
                item.id: item
                for item in (await db.execute(
                    select(SportTraining).where(SportTraining.id.in_(training_ids))
                )).scalars().all()
            }
    payments = (await db.execute(
        payments_query.order_by(SportPayment.review_requested_at.desc().nulls_last(), SportPayment.payment_date.desc(), SportPayment.id.desc()).limit(500)
    )).scalars().all() if include_payments else []
    payment_ids = {payment.id for payment in payments}
    gift_orders = {order.payment_id: order for order in (await db.scalars(
        select(SportGiftOrder).where(SportGiftOrder.payment_id.in_(payment_ids))
    )).all()} if payment_ids else {}
    membership_ids = {payment.membership_id for payment in payments if payment.membership_id is not None}
    membership_starts = dict((await db.execute(select(SportClientMembership.id, SportClientMembership.starts_on)
                         .where(SportClientMembership.id.in_(membership_ids)))).all()) if membership_ids else {}
    payer_ids = {payment.client_id for payment in payments if payment.client_id is not None}
    representatives = dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(payer_ids)))).all()) if payer_ids else {}
    team_members = (await db.execute(
        select(SportGymMember, User)
        .join(User, User.id == SportGymMember.user_id)
        .where(
            SportGymMember.organization_id == organization.id,
            SportGymMember.is_active.is_(True),
        )
    )).all()
    team_coaches = (await db.execute(
        select(SportCoach, User.phone)
        .outerjoin(User, User.id == SportCoach.user_id)
        .where(
            SportCoach.organization_id == organization.id,
            SportCoach.is_active.is_(True),
        ).order_by(SportCoach.sort_order, SportCoach.id)
    )).all()
    exception_rows = (await db.execute(
        select(SportTrainingException, SportTraining.code)
        .join(SportTraining, SportTraining.id == SportTrainingException.training_id)
        .where(
            SportTraining.organization_id == organization.id,
            SportTrainingException.is_cancelled.is_(True),
            *((SportTraining.coach_id == coach.id,) if membership is None else ()),
        )
    )).all()
    venue_rows = (await db.execute(
        select(SportVenue).where(
            SportVenue.organization_id == organization.id,
            SportVenue.is_active.is_(True),
        ).order_by(SportVenue.sort_order, SportVenue.id)
    )).scalars().all()
    discipline_rows = (await db.execute(
        select(SportDiscipline).where(
            SportDiscipline.organization_id == organization.id,
            SportDiscipline.is_active.is_(True),
        ).order_by(SportDiscipline.sort_order, SportDiscipline.id)
    )).scalars().all()
    plan_rows = (await db.execute(
        select(SportMembershipPlan).where(
            SportMembershipPlan.organization_id == organization.id,
            *((SportMembershipPlan.is_active.is_(True),)
              if not (permissions["edit_site"] and (include_hidden_plans or organization.slug == "sparta")) else ()),
        ).order_by(SportMembershipPlan.sort_order, SportMembershipPlan.id)
    )).scalars().all()
    gallery_rows = (await db.execute(
        select(SportGalleryImage).where(
            SportGalleryImage.organization_id == organization.id,
            SportGalleryImage.is_active.is_(True),
        ).order_by(SportGalleryImage.sort_order, SportGalleryImage.id)
    )).scalars().all()
    return {
        "role": membership.role if membership else "trainer",
        "viewerId": user.id,
        "viewerName": user.full_name or (membership.display_name if membership else coach.name) or "Сотрудник клуба",
        "permissions": permissions,
        "bookingCounts": {"new": counts[0], "needsTime": counts[1]},
        "newTrialCount": counts[2],
        "attention": attention,
        "canAssignPermissions": can_assign_permissions,
        "agreements": training_agreements(organization.training_agreements, use_sparta_defaults=slug == "sparta"),
        "today": club_today.isoformat(),
        "organization": {
            "id": organization.id, "slug": organization.slug, "name": organization.name,
            "city": organization.city, "address": organization.address, "phone": organization.phone,
            "email": organization.email, "description": organization.description,
            "logo_url": organization.logo_url,
            "cover_url": organization.cover_url,
            "vk_url": organization.vk_url,
            "telegram_url": organization.telegram_url,
            "allow_time_requests": organization.allow_time_requests,
            "track_attendance": organization.track_attendance,
            "panel_settings": organization.panel_settings,
            **({"partners": organization.partners or []} if slug == "sparta" else {}),
            "moderation_status": organization.moderation_status,
        },
        "venues": [
            {"id": item.id, "name": item.name, "address": item.address,
             "description": item.description, "hours": item.hours, "photo_url": photos[0] if photos else None, "photos": photos}
            for item in venue_rows for photos in [_sport_venue_photos(item, slug)]
        ],
        "disciplines": [
            {"id": item.id, "name": item.name, "description": item.description, "level": item.level, "photo_url": item.photo_url}
            for item in discipline_rows
        ],
        "plans": [
            {"id": item.id, "code": item.code, "name": item.name, "price": item.price, "is_active": item.is_active,
             "unit": item.unit, "items": item.items, "featured": item.featured, "booking_kind": _sport_plan_kind(item), "monthly": _sport_plan_monthly(item), "service_ids": item.service_ids, "checkout_settings": item.checkout_settings}
            for item in plan_rows
        ],
        "gallery": [
            {"id": item.id, "image_url": item.image_url, "alt_text": item.alt_text, "caption": item.caption, "sort_order": item.sort_order}
            for item in gallery_rows
        ],
        "coaches": [
            {"id": item.id, "name": item.name, "role": item.role, "tags": item.tags,
             "exp": item.experience, "about": item.bio, "photo": item.photo_url}
            for item, _ in team_coaches if membership is not None or item.id == coach.id
        ],
        "trainings": [
            {
                "id": item.code, "days": item.weekdays,
                "time": item.start_time.strftime("%H:%M"),
                "end": item.end_time.strftime("%H:%M"), "coach": item.coach, "coachId": item.coach_id,
                "venueId": item.venue_id,
                "gym": item.gym, "discipline": item.discipline, "active": item.is_active, "color": item.color, "acceptsTrials": item.accepts_trials,
            }
            for item in (await db.execute(
                select(SportTraining).where(
                    SportTraining.organization_id == organization.id,
                    *((SportTraining.coach_id == coach.id,) if coach and membership is None else ()),
                ).order_by(SportTraining.start_time, SportTraining.code)
            )).scalars().all()
        ],
        "bookings": [
            {
                "id": str(item.id), "name": item.contact_name, "phone": phones_by_user.get(item.client_id, ""),
                "email": item.contact_email, "experience": item.experience,
                "discipline": item.requested_discipline, "gym": item.requested_gym,
                "date": item.requested_date.isoformat() if item.requested_date else "",
                "time": _sport_booking_time(item, trainings_by_id.get(item.training_id)),
                "status": "new" if item.status == "pending" else item.status,
                "kind": item.kind, "participantId": item.participant_id, "plan": item.selected_plan, "cancelledBy": item.cancelled_by, "cancellationReason": item.cancellation_reason, "participant": item.participant,
                "childName": item.child_name,
                "childAge": str(item.child_age) if item.child_age is not None else "",
                "coach": trainings_by_id[item.training_id].coach if item.training_id in trainings_by_id else "",
                "sessionId": trainings_by_id[item.training_id].code if item.training_id in trainings_by_id else "",
            }
            for item in bookings
        ],
        "payments": [
            {**_sport_payment_card(item, organization), **(
                {"representative": representatives.get(item.client_id), "startsOn": membership_starts.get(item.membership_id)}
                if item.membership_id else {}
            ), **({"buyerName": gift_orders[item.id].buyer_name, "buyerPhone": gift_orders[item.id].buyer_phone,
                  "giverName": gift_orders[item.id].giver_name, "anonymous": gift_orders[item.id].anonymous}
                 if item.id in gift_orders else {})}
            for item in payments
        ],
        "team": ([
            _sport_staff_card(item, member.phone, member.full_name)
            for item, member in team_members if can_assign_permissions or (
                permissions[_SPORT_STAFF_PERMISSIONS[item.role]] and _can_manage_sport_member(membership, item)
            )
        ] + [
            _sport_staff_card(item, phone)
            for item, phone in team_coaches if permissions["manage_coaches"]
        ]) if membership is not None else [],
        "exceptions": {
            f"{item.class_date}:{code}": False
            for item, code in exception_rows
        },
        "can_manage": membership is not None,
    }


@router.get("/organizations/{slug}/manage/coach-notifications")
async def list_sport_coach_notifications(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, _, coach = await _gym_access(request, db, organization.id)
    if coach is None:
        raise HTTPException(403, "Уведомления доступны тренеру")
    rows = (await db.scalars(select(SportCoachNotification).where(
        SportCoachNotification.organization_id == organization.id,
        SportCoachNotification.coach_id == coach.id, SportCoachNotification.client_only.is_(False),
    ).order_by(SportCoachNotification.id.desc()).limit(30))).all()
    return [{"id": item.id, "text": item.text, "path": item.path} for item in rows]


@router.get("/organizations/{slug}/manage/participants")
async def list_sport_participants(
    request: Request, slug: str, query: str = Query("", max_length=100),
    page: int = Query(1, ge=1), db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not any(_can_sport(membership, key) for key in ("manage_bookings", "issue_memberships", "confirm_payments")):
        raise HTTPException(403, "Нет доступа к участникам клуба")
    statement = (
        select(SportParticipant, User.phone)
        .join(User, User.id == SportParticipant.user_id)
        .where(SportParticipant.organization_id == organization.id)
    )
    if query.strip():
        term = query.strip()
        statement = statement.where(or_(SportParticipant.name.icontains(term, autoescape=True), User.phone.contains(term, autoescape=True)))
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    rows = (await db.execute(statement.order_by(SportParticipant.name, SportParticipant.id).limit(30).offset((page - 1) * 30))).all()
    return {"total": total, "participants": [
        {"id": participant.id, "name": participant.name, "phone": phone, "kind": participant.kind}
        for participant, phone in rows
    ]}


@router.get("/organizations/{slug}/manage/bookings")
async def list_sport_bookings(
    request: Request, slug: str,
    query: str = Query("", max_length=120), gym: str = Query("", max_length=200),
    status: Literal["all", "new", "confirmed", "came", "no_show", "cancelled"] = "all",
    kind: Literal["all", "trial", "group", "individual"] = "all",
    coach_name: str = Query("", max_length=120),
    date_from: date | None = None, date_to: date | None = None,
    no_gym: bool = False,
    participant_id: int | None = Query(None, ge=1), client_booking: int | None = Query(None, ge=1),
    payment_status: Literal["all", "paid", "pending", "none"] = "all",
    format: Literal["json", "xlsx", "print", "pdf"] = "json",
    sort: Literal["default", "name", "phone", "gym", "coach", "date", "status"] = "default",
    descending: bool = False,
    needs_time: bool = False, page: int = Query(1, ge=1), per_page: int = Query(30, ge=1, le=100),
    archived: bool = False,
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, coach = await _gym_access(request, db, organization.id)
    archive_event = exists(select(SportBookingEvent.id).where(
        SportBookingEvent.booking_id == SportBooking.id,
        SportBookingEvent.organization_id == organization.id,
        SportBookingEvent.action == "archived",
    ))
    if archived and not _can_sport(membership, "manage_bookings"):
        raise HTTPException(403, "Нет доступа к архиву заявок")
    scope = [SportBooking.organization_id == organization.id, archive_event if archived else ~archive_event]
    if membership:
        if not _can_sport(membership, "manage_bookings"):
            raise HTTPException(403, "Нет доступа к заявкам клуба")
    elif coach:
        scope.append(or_(
            SportTraining.coach_id == coach.id,
            (SportBooking.training_id.is_(None)) & (SportBooking.coach_id == coach.id),
        ))
    else:
        raise HTTPException(403, "Нет доступа к заявкам клуба")

    if participant_id is not None and client_booking is not None:
        raise HTTPException(400, "Выберите одну карточку клиента")
    if participant_id is not None:
        person = await db.scalar(select(SportParticipant).where(
            SportParticipant.id == participant_id, SportParticipant.organization_id == organization.id,
        ))
        if person is None:
            raise HTTPException(404, "Клиент не найден")
        scope.append(_sport_booking_matches_participant(person))
    if client_booking is not None:
        anchor = (await db.execute(select(SportBooking.client_id, SportBooking.participant, _SPORT_PARTICIPANT_KEY)
            .where(SportBooking.id == client_booking, SportBooking.organization_id == organization.id))).one_or_none()
        if anchor is None:
            raise HTTPException(404, "Клиент не найден")
        scope.extend((SportBooking.client_id == anchor[0], SportBooking.participant == anchor[1],
                      _SPORT_PARTICIPANT_KEY == anchor[2]))

    can_view_payment = _can_sport(membership, "view_finances")
    if payment_status != "all" and not can_view_payment:
        raise HTTPException(403, "Нет доступа к оплатам")
    statement = (
        select(SportBooking, SportTraining, User.phone, SportCoach.name, SportPayment.status, SportPayment.id)
        .join(User, User.id == SportBooking.client_id)
        .outerjoin(SportTraining, SportTraining.id == SportBooking.training_id)
        .outerjoin(SportCoach, SportCoach.id == SportBooking.coach_id)
        .outerjoin(SportPayment, (SportPayment.booking_id == SportBooking.id) & (SportPayment.organization_id == organization.id))
        .where(*scope)
    )
    new_states = SportBooking.status.in_(["pending", "new"])
    if kind == "group":
        statement = statement.where(SportBooking.kind.not_in(["Пробное", "individual"]))
    elif kind != "all":
        statement = statement.where(SportBooking.kind == ("Пробное" if kind == "trial" else "individual"))
    if query.strip():
        term = query.strip()
        statement = statement.where(or_(
            SportBooking.contact_name.icontains(term, autoescape=True),
            SportBooking.child_name.icontains(term, autoescape=True),
            User.phone.contains(term, autoescape=True),
        ))
    if gym:
        statement = statement.where(SportBooking.requested_gym == gym)
    if no_gym:
        statement = statement.where(func.trim(SportBooking.requested_gym) == "")
    if coach_name.strip():
        statement = statement.where(func.coalesce(SportTraining.coach, SportCoach.name).icontains(coach_name.strip(), autoescape=True))
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(422, "Дата начала периода должна быть раньше даты окончания или совпадать с ней")
    if date_from is not None:
        statement = statement.where(SportBooking.requested_date >= date_from)
    if date_to is not None:
        statement = statement.where(SportBooking.requested_date <= date_to)
    if status != "all":
        statement = statement.where(new_states if status == "new" else SportBooking.status == status)
    if payment_status != "all":
        statement = statement.where(SportPayment.status.is_(None) if payment_status == "none" else SportPayment.status == payment_status)
    if needs_time:
        statement = statement.where(SportBooking.requested_date.is_(None), new_states)

    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    sort_columns = {"name": _SPORT_PARTICIPANT_NAME, "phone": User.phone, "gym": SportBooking.requested_gym,
                    "coach": func.coalesce(SportTraining.coach, SportCoach.name), "date": SportBooking.requested_date,
                    "status": SportBooking.status}
    ordering = [SportBooking.created_at.desc()]
    if sort != "default":
        columns = [sort_columns[sort]]
        if sort == "date":
            columns.append(func.coalesce(cast(SportBooking.start_time, Time), SportTraining.start_time))
        ordering = [(column.desc() if descending else column.asc()).nulls_last() for column in columns]
    ordered = statement.order_by(*ordering, SportBooking.id.desc())
    rows = (await db.execute(ordered.limit(per_page).offset((page - 1) * per_page) if format == "json" else ordered)).all()
    if format != "json":
        report = [("Спортсмен", "Дата", "Время", "Зал", "Тренер", "Тип", "Статус", "Оплата")]
        labels = {"pending": "Новая", "new": "Новая", "confirmed": "Подтверждена", "came": "Пришёл", "no_show": "Не пришёл", "cancelled": "Отменена"}
        report.extend(((item.child_name or item.contact_name) if item.participant == "child" else item.contact_name,
                       item.requested_date, _sport_booking_time(item, training), item.requested_gym,
                       training.coach if training else coach_name, item.kind, labels.get(item.status, item.status),
                       {"paid": "Подтверждена", "pending": "Ожидается"}.get(payment_state, "Счёт не выставлен") if can_view_payment else None)
                      for item, training, _, coach_name, payment_state, _ in rows)
        return _sport_table_export(format, "Записи", report)
    return {
        "total": total, "page": page,
        "bookings": [{
            "id": str(item.id), "name": item.contact_name, "phone": phone,
            "email": item.contact_email, "experience": item.experience,
            "discipline": item.requested_discipline, "gym": item.requested_gym,
            "date": item.requested_date.isoformat() if item.requested_date else "",
            "time": _sport_booking_time(item, training),
            "status": "new" if item.status == "pending" else item.status,
            "hadVisit": item.had_visit, "kind": item.kind, "participantId": item.participant_id, "plan": item.selected_plan, "cancelledBy": item.cancelled_by, "cancellationReason": item.cancellation_reason,
            "participant": item.participant, "childName": item.child_name,
            "childAge": str(item.child_age) if item.child_age is not None else "",
            "coach": training.coach if training else coach_name or "",
            "sessionId": training.code if training else "",
            **({"paymentStatus": payment_state or "none", "paymentId": payment_id} if can_view_payment else {}),
        } for item, training, phone, coach_name, payment_state, payment_id in rows],
    }


async def _sport_clients_access(request: Request, db: AsyncSession, slug: str):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_bookings"):
        raise HTTPException(403, "Нет доступа к клиентам клуба")
    return organization, membership


async def _sport_clients_organization(request: Request, db: AsyncSession, slug: str) -> SportOrganization:
    organization, _ = await _sport_clients_access(request, db, slug)
    return organization


_SPORT_PARTICIPANT_KEY = case(
    (SportBooking.participant_id.is_not(None), cast(SportBooking.participant_id, String)),
    (SportBooking.participant == "child", func.lower(func.trim(func.coalesce(SportBooking.child_name, "")))),
    else_="",
)
_SPORT_PARTICIPANT_NAME = case(
    (SportBooking.participant == "child", func.coalesce(func.nullif(SportBooking.child_name, ""), SportBooking.contact_name)),
    else_=SportBooking.contact_name,
)

_SPORT_LEGACY_IDENTITY = case(
    (SportBooking.participant == "self", "self"),
    else_=func.concat("child:", func.lower(func.trim(SportBooking.child_name))),
)


def _sport_booking_matches_participant(person):
    return (SportBooking.client_id == person.user_id) & or_(
        SportBooking.participant_id == person.id,
        SportBooking.participant_id.is_(None) & (_SPORT_LEGACY_IDENTITY == person.identity_key),
    )


def _sport_membership_covers(on_date: date):
    return (SportClientMembership.starts_on <= on_date) & (SportClientMembership.ends_on >= on_date)


def _sport_membership_is_active(on_date: date):
    return _sport_membership_covers(on_date) & (SportPayment.status == "paid")


def _sport_membership_expires_soon(on_date: date):
    membership = SportClientMembership
    renewed = aliased(SportClientMembership)
    paid = aliased(SportPayment)
    return (
        exists(select(paid.id).where(paid.membership_id == membership.id, paid.status == "paid"))
        &
        (membership.starts_on <= on_date)
        & membership.ends_on.between(on_date, on_date + timedelta(days=7))
        & ~exists(select(renewed.id).join(paid, paid.membership_id == renewed.id).where(
            paid.status == "paid",
            renewed.participant_id == membership.participant_id,
            renewed.starts_on > membership.ends_on,
        ))
    )


@router.get("/organizations/{slug}/manage/active-members")
async def list_active_sport_members(request: Request, slug: str, page: int = Query(1, ge=1),
                                    as_of: date | None = None,
                                    name: str = Query("", max_length=100),
                                    min_age: int | None = Query(None, ge=5, le=17),
                                    max_age: int | None = Query(None, ge=5, le=17),
                                    gym: str = Query("", max_length=200),
                                    db: AsyncSession = Depends(get_db)):
    club = await _sport_clients_organization(request, db, slug)
    if min_age is not None and max_age is not None and min_age > max_age:
        raise HTTPException(422, "Минимальный возраст должен быть меньше максимального или совпадать с ним")
    check_date = as_of or datetime.now(sport_club_timezone(club)).date()
    entitlement = select(SportClientMembership.id).join(SportPayment, SportPayment.membership_id == SportClientMembership.id).where(
        SportClientMembership.participant_id == SportParticipant.id,
        SportPayment.organization_id == club.id,
        _sport_membership_is_active(check_date),
    )
    if gym:
        entitlement = entitlement.join(SportTraining, SportTraining.id == SportClientMembership.training_id).where(
            SportTraining.organization_id == club.id, SportTraining.gym == gym,
        )
    query = (select(SportParticipant.id, SportParticipant.name,
                    func.coalesce(SportParticipant.manual_contact_name, User.full_name), User.phone)
        .join(User, User.id == SportParticipant.user_id).where(SportParticipant.organization_id == club.id,
            entitlement.exists()))
    if name.strip():
        query = query.where(SportParticipant.name.icontains(name.strip(), autoescape=True))
    if min_age is not None:
        query = query.where(SportParticipant.age >= min_age)
    if max_age is not None:
        query = query.where(SportParticipant.age <= max_age)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await db.execute(query.order_by(SportParticipant.name, SportParticipant.id).offset((page - 1) * 30).limit(30))).all()
    return {"asOf": check_date, "total": total,
            "members": [{"id": row[0], "name": row[1], "representative": row[2], "phone": row[3]} for row in rows],
            "has_more": page * 30 < total}


@router.get("/organizations/{slug}/manage/clients")
async def list_sport_clients(
    request: Request,
    slug: str,
    search: str = Query("", max_length=160),
    cohort: Literal["all", "active", "trial"] = "all",
    month: date | None = None,
    age: int | None = Query(None, ge=5, le=120), gym: str = Query("", max_length=300),
    coach: str = Query("", max_length=160),
    offset: int = Query(0, ge=0),
    limit: int = Query(40, ge=1, le=100),
    format: Literal["json", "xlsx", "print", "pdf"] = "json",
    db: AsyncSession = Depends(get_db),
):
    organization, membership = await _sport_clients_access(request, db, slug)
    person = SportParticipant
    booking_matches = [SportBooking.organization_id == organization.id, _sport_booking_matches_participant(person)]
    latest = select(SportBooking.id).where(*booking_matches).correlate(person).order_by(
        SportBooking.created_at.desc(), SportBooking.id.desc()).limit(1).scalar_subquery()
    recent = aliased(SportBooking)
    visits = select(func.count()).where(*booking_matches, SportBooking.status == "came").correlate(person).scalar_subquery()
    last_visit = select(func.max(SportBooking.requested_date)).where(
        *booking_matches, SportBooking.status == "came").correlate(person).scalar_subquery()
    period = select(SportClientMembership.id).join(SportPayment, SportPayment.membership_id == SportClientMembership.id).where(
        SportClientMembership.participant_id == person.id, SportPayment.organization_id == organization.id,
    ).correlate(person)
    today = datetime.now(sport_club_timezone(organization)).date()
    payment_status = literal(None, String())
    if _can_sport(membership, "view_finances"):
        payment_status = case(
            (period.where(_sport_membership_is_active(today)).exists(), "paid"),
            (period.where(_sport_membership_covers(today), SportPayment.status == "pending").exists(), "pending"),
            else_="none",
        )
    first = (month or today).replace(day=1)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    month_right = period.where(SportPayment.status == "paid", SportClientMembership.starts_on <= last,
                              SportClientMembership.ends_on >= first)
    assignment = SportPayment.period_parts[SportPayment.month]["assignment"]
    if gym or coach:
        month_right = month_right.outerjoin(SportTraining, SportTraining.id == SportClientMembership.training_id)
        if gym:
            month_right = month_right.where(func.coalesce(assignment["gym"].astext, SportTraining.gym) == gym)
        if coach:
            month_right = month_right.where(func.coalesce(assignment["coach"].astext, SportTraining.coach).icontains(coach, autoescape=True))
    paid_month = month_right.exists()
    trial_visit = (SportBooking.status == "came") & (SportBooking.kind == "Пробное")
    registered = select(
        person.id.label("id"), person.id.label("participant_id"), person.name.label("name"),
        func.coalesce(person.manual_contact_name, User.full_name).label("contact"),
        User.phone.label("phone"), person.kind.label("participant"),
        visits.label("visits"), last_visit.label("last_visit"), recent.status.label("booking_status"),
        recent.requested_gym.label("gym"),
        (paid_month if cohort == "active" else period.where(_sport_membership_is_active(today)).exists()).label("active"),
        payment_status.label("payment_status"),
    ).select_from(person).join(User, User.id == person.user_id).outerjoin(recent, recent.id == latest).where(
        person.organization_id == organization.id,
    )

    if cohort == "active":
        registered = registered.where(paid_month)
        if age is not None:
            registered = registered.where(person.age == age)
    elif cohort == "trial":
        registered = registered.where(exists(select(SportBooking.id).where(*booking_matches, trial_visit)))

    participant = (SportBooking.client_id, SportBooking.participant, _SPORT_PARTICIPANT_KEY)
    history = select(
        SportBooking.id.label("id"),
        cast(literal(None), SportParticipant.id.type).label("participant_id"),
        _SPORT_PARTICIPANT_NAME.label("name"),
        SportBooking.contact_name.label("contact"),
        User.phone.label("phone"),
        SportBooking.participant.label("participant"),
        func.count().filter(SportBooking.status == "came").over(partition_by=participant).label("visits"),
        func.max(SportBooking.requested_date).filter(SportBooking.status == "came")
        .over(partition_by=participant).label("last_visit"),
        SportBooking.status.label("booking_status"), SportBooking.requested_gym.label("gym"),
        literal(False).label("active"),
        literal(None, String()).label("payment_status"),
        func.row_number().over(partition_by=participant, order_by=(SportBooking.created_at.desc(), SportBooking.id.desc()))
        .label("latest"),
    ).join(User, User.id == SportBooking.client_id).where(
        SportBooking.organization_id == organization.id,
        ~exists(select(person.id).where(person.organization_id == organization.id, _sport_booking_matches_participant(person))),
    )
    if cohort == "trial":
        history = history.where(trial_visit)
    history = history.subquery()
    legacy = select(*(column for column in history.c if column.key != "latest")).where(history.c.latest == 1)
    directory = (registered if cohort == "active" else union_all(registered, legacy)).subquery()
    query = select(directory)
    if term := search.strip():
        matches = [directory.c.name.icontains(term, autoescape=True), directory.c.contact.icontains(term, autoescape=True)]
        phone = try_normalize_phone(term)
        digits = re.sub(r"\D", "", term)
        if digits:
            matches.append(directory.c.phone.contains(phone or digits))
        query = query.where(or_(*matches))
    ordered = query.order_by(func.lower(directory.c.name), directory.c.participant_id, directory.c.id)
    rows = (await db.execute(ordered.offset(offset).limit(limit + 1) if format == "json" else ordered)).mappings().all()
    if format != "json":
        passes = {}
        memberships = (await db.scalars(select(SportClientMembership).where(
            SportClientMembership.participant_id.in_([row.participant_id for row in rows if row.participant_id is not None]),
        ).order_by(SportClientMembership.starts_on.desc(), SportClientMembership.id))).all()
        for item in memberships:
            dates = f"{item.starts_on} — {item.ends_on}" if item.ends_on else str(item.starts_on)
            passes.setdefault(item.participant_id, []).append(f"{item.plan_name} ({dates})")
        report = [("Спортсмен", "Представитель", "Телефон", "Активный абонемент", "Абонементы", "Зал", "Посещения", "Последний визит")]
        report.extend((row.name, row.contact, row.phone, "Да" if row.active else "Нет", "\n".join(passes.get(row.participant_id, [])),
                       row.gym, row.visits, row.last_visit) for row in rows)
        return _sport_table_export(format, "Клиенты", report)
    return {
        "clients": [dict(row) for row in rows[:limit]],
        "has_more": len(rows) > limit,
    }


@router.get("/organizations/{slug}/manage/clients/{participant_id:int}/overview")
async def sport_client_overview(
    request: Request, slug: str, participant_id: int, db: AsyncSession = Depends(get_db),
):
    organization, member = await _sport_clients_access(request, db, slug)
    row = (await db.execute(select(SportParticipant, User.phone, User.full_name).join(User, User.id == SportParticipant.user_id).where(
        SportParticipant.id == participant_id, SportParticipant.organization_id == organization.id,
    ))).one_or_none()
    if row is None:
        raise HTTPException(404, "Участник не найден")
    participant, phone, account_name = row
    last_visit = await db.scalar(select(func.max(SportBooking.requested_date)).where(
        SportBooking.organization_id == organization.id, SportBooking.status == "came",
        _sport_booking_matches_participant(participant),
    ))
    result = {
        "phone": phone, "lastVisit": last_visit, "followup": participant.followup,
        "profile": {
            "name": participant.name, "kind": participant.kind, "age": participant.age,
            "heightCm": participant.height_cm, "weightKg": participant.weight_kg,
            "representative": (participant.manual_contact_name or account_name) if participant.kind == "child" else None,
        },
    }
    if _can_sport(member, "view_finances"):
        zone = sport_club_timezone(organization)
        today = datetime.now(zone).date()
        memberships = (await db.execute(select(SportClientMembership, SportPayment).outerjoin(
            SportPayment, (SportPayment.membership_id == SportClientMembership.id)
            & (SportPayment.organization_id == organization.id),
        ).where(
            SportClientMembership.participant_id == participant.id,
        ).order_by(SportClientMembership.starts_on.desc(), SportClientMembership.id.desc()))).all()
        result["memberships"] = [{
            "id": item.id, "plan": item.plan_name, "startsOn": item.starts_on, "endsOn": item.ends_on,
            "coversToday": item.starts_on <= today and (item.ends_on is None or today <= item.ends_on),
            "paidOn": payment.paid_at.astimezone(zone).date() if payment and payment.paid_at else None,
            "paymentStatus": payment.status if payment else None,
        } for item, payment in memberships]
    return result


@router.put("/organizations/{slug}/manage/clients/{participant_id:int}/profile")
async def update_sport_client_profile(
    request: Request, slug: str, participant_id: int, data: SportClientProfileUpdate,
    db: AsyncSession = Depends(get_db),
):
    organization, member = await _sport_clients_access(request, db, slug)
    participant = await db.scalar(select(SportParticipant).where(
        SportParticipant.id == participant_id, SportParticipant.organization_id == organization.id,
        SportParticipant.kind == data.kind,
    ).with_for_update())
    if participant is None:
        raise HTTPException(404, "Участник не найден")
    if len(data.name.strip()) < 2 or (participant.kind == "child" and data.age is None):
        raise HTTPException(422, "Проверьте имя и возраст спортсмена")
    changes = {"name": data.name.strip()}
    for field in ("age", "height_cm", "weight_kg"):
        if field in data.model_fields_set:
            changes[field] = getattr(data, field)
    if participant.kind == "child" and "representative" in data.model_fields_set:
        changes["manual_contact_name"] = (data.representative or "").strip() or None
    modified = [field for field, value in changes.items() if getattr(participant, field) != value]
    for field in modified:
        setattr(participant, field, changes[field])
    if modified:
        db.add(AdminAudit(actor_id=member.user_id, action="sport_client_profile_update", target_type="sport_participant",
                          target_id=participant.id, detail=f"club={organization.id}; fields={','.join(modified)}"))
    await db.commit()
    return {"ok": True}


@router.get("/organizations/{slug}/manage/coach-roster")
async def sport_coach_roster(
    request: Request,
    slug: str,
    coach_id: int | None = Query(None, ge=1),
    kind: Literal["regular", "trial"] = "regular",
    page: int = Query(1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, member, own_coach = await _gym_access(request, db, organization.id)
    target_id = coach_id if coach_id is not None else (own_coach.id if own_coach else None)
    if not (_can_sport(member, "manage_bookings") or (own_coach and target_id == own_coach.id)):
        raise HTTPException(403, "Нет доступа к спортсменам этого тренера")
    if target_id is None or not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == target_id, SportCoach.organization_id == organization.id,
    )):
        raise HTTPException(404, "Тренер не найден")

    if kind == "trial":
        query = select(
            SportBooking.id, SportBooking.participant_id.label("participantId"),
            _SPORT_PARTICIPANT_NAME.label("name"), SportBooking.requested_gym.label("gym"),
            SportBooking.requested_discipline.label("discipline"), SportBooking.requested_date.label("date"),
            func.coalesce(cast(SportBooking.start_time, Time), SportTraining.start_time).label("time"),
            SportBooking.status,
        ).outerjoin(SportTraining, (SportTraining.id == SportBooking.training_id)
                    & (SportTraining.organization_id == organization.id)).where(
            SportBooking.organization_id == organization.id, SportBooking.kind == "Пробное",
            or_(SportTraining.coach_id == target_id,
                SportBooking.training_id.is_(None) & (SportBooking.coach_id == target_id)),
        )
        ordering = (query.selected_columns.date.desc().nulls_first(), SportBooking.id.desc())
    else:
        today = datetime.now(sport_club_timezone(organization)).date()
        regular_visits = select(
            SportParticipant.id.label("participant_id"), SportBooking.training_id,
            func.max(SportBooking.requested_date).label("last_visit"),
        ).select_from(SportParticipant).join(SportBooking, _sport_booking_matches_participant(SportParticipant)).join(
            SportTraining, SportTraining.id == SportBooking.training_id,
        ).where(
            SportParticipant.organization_id == organization.id, SportBooking.organization_id == organization.id,
            SportTraining.organization_id == organization.id, SportTraining.coach_id == target_id,
            SportBooking.status == "came", SportBooking.kind.not_in(["Пробное", "individual"]),
        ).group_by(SportParticipant.id, SportBooking.training_id).subquery()
        active_groups = select(
            SportClientMembership.participant_id, SportClientMembership.training_id,
        ).join(SportPayment, SportPayment.membership_id == SportClientMembership.id).where(
            SportPayment.organization_id == organization.id, _sport_membership_is_active(today),
        )
        roster = active_groups.union(select(regular_visits.c.participant_id, regular_visits.c.training_id)
                                     .where(regular_visits.c.last_visit >= today - timedelta(days=30))).subquery()
        query = select(
            SportParticipant.id.label("participantId"), SportParticipant.name, SportTraining.id.label("groupId"),
            SportTraining.gym, SportTraining.discipline, regular_visits.c.last_visit.label("date"),
        ).select_from(roster).join(SportParticipant, SportParticipant.id == roster.c.participant_id).join(
            SportTraining, SportTraining.id == roster.c.training_id,
        ).outerjoin(regular_visits, (regular_visits.c.participant_id == roster.c.participant_id)
                    & (regular_visits.c.training_id == roster.c.training_id)).where(
            SportParticipant.organization_id == organization.id, SportTraining.organization_id == organization.id,
            SportTraining.coach_id == target_id, SportTraining.is_active.is_(True),
        )
        ordering = (SportParticipant.name, SportParticipant.id, SportTraining.id)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await db.execute(query.order_by(*ordering).offset((page - 1) * 30).limit(30))).mappings()
    return {"rows": [dict(row) for row in rows], "total": total}


@router.put("/organizations/{slug}/manage/clients/{participant_id:int}/followup")
async def update_sport_client_followup(
    request: Request, slug: str, participant_id: int, data: SportClientFollowupInput,
    db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    participant = await db.scalar(select(SportParticipant).where(
        SportParticipant.id == participant_id, SportParticipant.organization_id == organization.id,
    ))
    if participant is None:
        raise HTTPException(404, "Участник не найден")
    participant.followup = data.model_dump(mode="json")
    await db.commit()
    return {"followup": participant.followup}


@router.get("/organizations/{slug}/manage/clients/family")
async def lookup_sport_client_family(request: Request, slug: str, phone: str = Query(max_length=32),
                                    db: AsyncSession = Depends(get_db)):
    organization = await _sport_clients_organization(request, db, slug)
    number = try_normalize_phone(phone)
    if number is None:
        raise HTTPException(422, "Введите корректный номер телефона")
    participants = (await db.scalars(select(SportParticipant).join(User, User.id == SportParticipant.user_id).where(
        SportParticipant.organization_id == organization.id, User.phone == number,
    ).order_by(SportParticipant.name, SportParticipant.id))).all()
    return {"participants": [{"id": person.id, "name": person.name, "kind": person.kind, "age": person.age}
                             for person in participants]}


@router.post("/organizations/{slug}/manage/clients")
async def create_sport_client(request: Request, slug: str, data: SportManualClientInput,
                              db: AsyncSession = Depends(get_db)):
    organization = await _sport_clients_organization(request, db, slug)
    phone = try_normalize_phone(data.phone)
    name = data.name.strip()
    contact = data.representative.strip() if data.kind == "child" else name
    if phone is None or len(name) < 2 or len(contact) < 2 or (data.kind == "child" and data.age is None):
        raise HTTPException(422, "Проверьте телефон, ФИО и возраст ребёнка")
    user = await db.scalar(select(User).where(User.phone == phone))
    if user is None:
        await db.execute(pg_insert(User).values(
            phone=phone, full_name=contact, hashed_password=get_password_hash(secrets.token_hex(32)),
            role=UserRole.CLIENT, is_active=True, is_guest=True,
        ).on_conflict_do_nothing(index_elements=[User.phone]))
        user = (await db.scalars(select(User).where(User.phone == phone))).one()
    participant_id = await _sport_participant(
        db, organization, user, data.kind, name, data.age if data.kind == "child" else None,
        manual_contact_name=contact,
    )
    await db.commit()
    return {"id": participant_id}


@router.get("/organizations/{slug}/manage/visits/calendar")
async def get_sport_visit_calendar(
    request: Request,
    slug: str,
    month: date,
    db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    if not organization.track_attendance:
        raise HTTPException(409, "Общий журнал посещений отключён")
    start = month.replace(day=1)
    end = month.replace(day=monthrange(month.year, month.month)[1])
    rows = (await db.execute(
        select(SportBooking.requested_date, func.count()).where(
            SportBooking.organization_id == organization.id,
            SportBooking.status == "came",
            SportBooking.requested_date >= start,
            SportBooking.requested_date <= end,
        ).group_by(SportBooking.requested_date)
    )).all()
    return {"counts": {day.isoformat(): count for day, count in rows}}


@router.get("/organizations/{slug}/manage/visits")
async def list_sport_visits(
    request: Request,
    slug: str,
    day: date | None = None,
    start: date | None = None, end: date | None = None,
    name: str = Query("", max_length=100), gym: str = Query("", max_length=200), coach: str = Query("", max_length=160),
    client: int | None = Query(None, ge=1),
    offset: int = Query(0, ge=0),
    limit: int = Query(40, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    if not organization.track_attendance:
        raise HTTPException(409, "Общий журнал посещений отключён")
    if sum((day is not None, client is not None, start is not None or end is not None)) != 1:
        raise HTTPException(400, "Выберите дату или клиента")
    query = select(SportBooking, SportTraining, SportCoach.name).outerjoin(
        SportTraining, SportTraining.id == SportBooking.training_id
    ).outerjoin(SportCoach, SportCoach.id == SportBooking.coach_id).where(
        SportBooking.organization_id == organization.id, SportBooking.status == "came"
    )
    if name:
        query = query.where(_SPORT_PARTICIPANT_NAME.icontains(name, autoescape=True))
    if gym:
        query = query.where(SportBooking.requested_gym == gym)
    if coach:
        query = query.where(func.coalesce(SportTraining.coach, SportCoach.name).icontains(coach, autoescape=True))
    if start or end:
        if not start or not end or start > end:
            raise HTTPException(422, "Проверьте границы периода")
        query = query.where(SportBooking.requested_date.between(start, end)).order_by(SportBooking.requested_date.desc())
    elif day is not None:
        query = query.where(SportBooking.requested_date == day).order_by(SportBooking.requested_gym)
    else:
        anchor = (await db.execute(
            select(SportBooking.client_id, SportBooking.participant, _SPORT_PARTICIPANT_KEY).where(
                SportBooking.id == client, SportBooking.organization_id == organization.id
            )
        )).one_or_none()
        if anchor is None:
            raise HTTPException(404, "Клиент не найден")
        query = query.where(
            SportBooking.client_id == anchor[0],
            SportBooking.participant == anchor[1],
            _SPORT_PARTICIPANT_KEY == anchor[2],
        ).order_by(SportBooking.requested_date.desc().nulls_last())
    # For older visits the training time is the only available time.
    visit_time = func.coalesce(cast(SportBooking.start_time, Time), SportTraining.start_time)
    rows = (await db.execute(query.order_by(visit_time.nulls_last(), SportBooking.id).offset(offset).limit(limit + 1))).all()
    return {
        "visits": [
            {"id": booking.id,
             "name": (booking.child_name or booking.contact_name) if booking.participant == "child" else booking.contact_name,
             "date": booking.requested_date, "time": _sport_booking_time(booking, training),
             "gym": booking.requested_gym, "discipline": booking.requested_discipline,
             "coach": training.coach if training else coach_name or ""}
            for booking, training, coach_name in rows[:limit]
        ],
        "has_more": len(rows) > limit,
    }


@router.put("/organizations/{slug}/manage/schedule")
async def update_sport_schedule(
    request: Request,
    slug: str,
    data: SportScheduleUpdate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, coach = await _gym_access(request, db, organization.id)
    if membership is None and coach is None:
        raise HTTPException(status_code=403, detail="Нет доступа к расписанию клуба")
    if membership is not None and not _can_sport(membership, "manage_schedule"):
        raise HTTPException(403, "Нет прав для изменения расписания")
    if membership is None and data.exceptions:
        raise HTTPException(403, "Отменять занятия может сотрудник с доступом к расписанию клуба")
    codes = [item.id for item in data.trainings]
    if len(codes) != len(set(codes)):
        raise HTTPException(status_code=400, detail="Идентификаторы тренировок должны быть уникальными")

    training_by_code = {
        item.code: item
        for item in (await db.execute(
            select(SportTraining).where(SportTraining.organization_id == organization.id)
            .order_by(SportTraining.id).with_for_update()
        )).scalars().all()
    }
    if coach is not None and membership is None:
        if any(
            code not in training_by_code
            or training_by_code[code].coach_id != coach.id
            or next(item for item in data.trainings if item.id == code).coach != coach.name
            for code in codes
        ):
            raise HTTPException(status_code=403, detail="Тренер может менять только своё расписание")

    venue_rows = (await db.execute(
        select(SportVenue).where(
            SportVenue.organization_id == organization.id,
            SportVenue.is_active.is_(True),
        )
    )).scalars().all()
    coach_rows = (await db.execute(
        select(SportCoach).where(
            SportCoach.organization_id == organization.id,
            SportCoach.is_active.is_(True),
        )
    )).scalars().all()
    discipline_rows = (await db.execute(
        select(SportDiscipline).where(
            SportDiscipline.organization_id == organization.id,
            SportDiscipline.is_active.is_(True),
        )
    )).scalars().all()
    venues_by_address = {item.address: item for item in venue_rows}
    coaches_by_name = {item.name: item for item in coach_rows}
    coaches_by_id = {item.id: item for item in coach_rows}
    coach_name_counts = Counter(item.name for item in coach_rows)
    disciplines_by_name = {item.name: item for item in discipline_rows}
    changed = {}
    added_training = False
    for item in data.trainings:
        training = training_by_code.get(item.id)
        old_coach_name = training.coach if training is not None else ""
        explicit_coach = coaches_by_id.get(item.coachId) if item.coachId is not None else None
        keeps_current_coach = training is not None and item.coachId == training.coach_id and item.coach == old_coach_name
        if item.coachId is not None and not keeps_current_coach and (explicit_coach is None or explicit_coach.name != item.coach):
            raise HTTPException(400, "Выберите действующего тренера клуба")
        if membership is not None and explicit_coach is None and coach_name_counts[item.coach] > 1 and (
            training is None or training.coach_id is None or item.coach != old_coach_name
        ):
            raise HTTPException(409, "В клубе несколько тренеров с таким именем. Укажите нужного тренера.")
        if training is None:
            if coach is not None and membership is None:
                raise HTTPException(status_code=403, detail="Тренер не может создавать тренировки")
            training = SportTraining(
                organization_id=organization.id,
                code=item.id,
                weekdays=item.days,
                start_time=item.time,
                end_time=item.end,
                coach=item.coach,
                gym=item.gym,
                discipline=item.discipline,
                is_active=item.active,
                color=item.color,
            )
            db.add(training)
            added_training = True
        training.weekdays = item.days
        training.start_time = item.time
        training.end_time = item.end
        training.coach = coach.name if coach is not None and membership is None else item.coach
        training.gym = item.gym
        training.discipline = item.discipline
        training.is_active = item.active
        training.color = item.color
        if item.acceptsTrials is not None:
            training.accepts_trials = item.acceptsTrials
        training.coach_id = (
            coach.id
            if coach is not None and membership is None
            else explicit_coach.id if explicit_coach is not None
            else training.coach_id if training.coach_id is not None and item.coach == old_coach_name
            else coaches_by_name[item.coach].id if item.coach in coaches_by_name else None
        )
        training.venue_id = venues_by_address[item.gym].id if item.gym in venues_by_address else None
        training.discipline_id = disciplines_by_name[item.discipline].id if item.discipline in disciplines_by_name else None
        changed[item.id] = training

    if added_training and data.exceptions:
        await db.flush()
    for key, is_active in data.exceptions.items():
        try:
            date_text, code = key.split(":", 1)
            exception_date = date.fromisoformat(date_text)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Некорректная дата отмены")
        training = changed.get(code) or training_by_code.get(code)
        if training is None:
            raise HTTPException(status_code=400, detail="Тренировка для отмены не найдена")
        exception = (await db.execute(
            select(SportTrainingException).where(
                SportTrainingException.training_id == training.id,
                SportTrainingException.class_date == exception_date,
            )
        )).scalar_one_or_none()
        if is_active:
            if exception is not None:
                await db.delete(exception)
        elif exception is None:
            db.add(SportTrainingException(
                training_id=training.id,
                class_date=exception_date,
                is_cancelled=True,
            ))
        else:
            exception.is_cancelled = True
        if not is_active:
            affected = (await db.scalars(update(SportBooking).where(
                SportBooking.organization_id == organization.id,
                SportBooking.training_id == training.id,
                SportBooking.requested_date == exception_date,
                SportBooking.status.in_(["pending", "new", "confirmed", "no_show"]),
            ).values(status="cancelled", cancelled_by="club", cancellation_reason="Занятие отменено").returning(SportBooking))).all()
            for booking in affected:
                await stage_sport_notification(db, organization, booking, "cancelled", training)
    await db.commit()
    return {"ok": True}


@router.delete("/organizations/{slug}/bookings/{booking_id}")
async def delete_sport_booking(request: Request, slug: str, booking_id: int, db: AsyncSession = Depends(get_db)):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Заявка не найдена")
    actor, member, _ = await _gym_access(request, db, club.id)
    if not _can_sport(member, "manage_bookings"):
        raise HTTPException(403, "Нет права удалять заявку")
    booking = await db.scalar(select(SportBooking).where(SportBooking.organization_id == club.id,
                              SportBooking.id == booking_id).with_for_update())
    if not booking:
        raise HTTPException(404, "Заявка не найдена")
    if booking.had_visit or booking.status == "came":
        raise HTTPException(409, "Заявку с фактическим визитом нельзя удалить")
    payment = await db.scalar(select(SportPayment).where(SportPayment.organization_id == club.id,
                              SportPayment.booking_id == booking.id).with_for_update())
    if payment and payment.status == "paid":
        raise HTTPException(409, "Сначала снимите отметку об оплате")
    if payment:
        raise HTTPException(409, "Сначала аннулируйте выставленный счёт")
    if await db.scalar(select(SportBookingEvent.id).where(
        SportBookingEvent.organization_id == club.id, SportBookingEvent.booking_id == booking.id,
        SportBookingEvent.action == "archived",
    ).limit(1)):
        return {"ok": True}
    db.add(SportBookingEvent(organization_id=club.id, booking_id=booking.id, actor_id=actor.id, action="archived",
           details={"participantId": booking.participant_id, "paymentId": payment.id if payment else None,
                    "status": booking.status, "date": str(booking.requested_date) if booking.requested_date else None}))
    if booking.status != "cancelled":
        booking.status = "cancelled"
        booking.cancelled_by = "club"
        booking.cancellation_reason = "Заявка перемещена в архив"
    await db.commit()
    return {"ok": True}


@router.post("/organizations/{slug}/bookings/{booking_id}/status")
async def update_sport_booking_status(
    request: Request,
    slug: str,
    booking_id: int,
    status_value: str = Form(..., alias="status"),
    reason: str = Form("", max_length=255),
    db: AsyncSession = Depends(get_db),
):
    if status_value not in {"pending", "confirmed", "came", "no_show", "cancelled"}:
        raise HTTPException(status_code=400, detail="Недопустимый статус заявки")
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, coach = await _gym_access(request, db, organization.id)
    if membership is None and coach is None:
        raise HTTPException(status_code=403, detail="Нет доступа к заявкам этого клуба")
    if membership is not None and not _can_sport(membership, "manage_bookings"):
        raise HTTPException(403, "Нет прав для изменения заявок")
    booking = (await db.execute(
        select(SportBooking).where(
            SportBooking.id == booking_id,
            SportBooking.organization_id == organization.id,
        ).with_for_update()
    )).scalar_one_or_none()
    if booking is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    if membership is None:
        assigned = booking.coach_id == coach.id if booking.training_id is None else (await db.scalar(
            select(SportTraining.id).where(
                SportTraining.id == booking.training_id,
                SportTraining.coach_id == coach.id,
            )
        ) is not None)
        if not assigned:
            raise HTTPException(status_code=403, detail="Тренер может менять только заявки на свои занятия")
    if await db.scalar(select(SportBookingEvent.id).where(
        SportBookingEvent.organization_id == organization.id,
        SportBookingEvent.booking_id == booking.id,
        SportBookingEvent.action == "archived",
    ).limit(1)):
        raise HTTPException(409, "Заявка находится в архиве")
    trial_visit = (organization.slug == "sparta" and booking.kind == "Пробное"
                   and status_value == "came" and booking.status in {"confirmed", "came"})
    if status_value in {"came", "no_show"} and not organization.track_attendance and not trial_visit:
        raise HTTPException(409, "Учёт посещений отключён в настройках клуба")
    if status_value in {"came", "no_show"} and booking.status == "cancelled":
        raise HTTPException(409, "По отменённой записи нельзя отмечать посещаемость")
    training = await db.get(SportTraining, booking.training_id) if booking.training_id else None
    if status_value in {"came", "no_show"} and booking.attendance_coach_id is None:
        booking.attendance_coach_id = training.coach_id if training else booking.coach_id
    if status_value == "came" and booking.start_time is None:
        if booking.requested_date is None:
            now = datetime.now(sport_club_timezone(organization)).replace(tzinfo=None)
            booking.requested_date = now.date()
            booking.start_time = now
        elif training is not None:
            booking.start_time = datetime.combine(booking.requested_date, training.start_time)
            booking.end_time = datetime.combine(booking.requested_date, training.end_time)
    if status_value == "came":
        booking.had_visit = True
    previous = booking.status
    if status_value == "cancelled" and previous != "cancelled":
        booking.cancelled_by = "club"
        booking.cancellation_reason = reason.strip() or None
    elif status_value != "cancelled":
        booking.cancelled_by = None
        booking.cancellation_reason = None
    booking.status = status_value
    if previous != status_value and status_value in {"confirmed", "cancelled"}:
        await stage_sport_notification(db, organization, booking, status_value)
    await db.commit()
    return {"ok": True, "status": status_value,
            "date": booking.requested_date.isoformat() if booking.requested_date else "",
            "time": booking.start_time.strftime("%H:%M") if booking.start_time else ""}


async def _save_sport_staff_profile(
    db: AsyncSession,
    staff: SportCoach | SportGymMember,
    *,
    name: str,
    contact_phone: str | None,
    individual_contact: bool | None,
    about: str | None,
    title: str | None,
    experience: str | None,
    tags: str | None,
    photo: UploadFile | None,
    remove_photo: bool = False,
):
    if contact_phone is not None:
        staff.contact_phone = try_normalize_phone(contact_phone) if contact_phone.strip() else None
        if contact_phone.strip() and staff.contact_phone is None:
            raise HTTPException(400, "Проверьте контактный телефон")
    if isinstance(staff, SportCoach):
        if individual_contact is not None:
            staff.individual_contact = individual_contact
        if staff.name != name and staff.id is not None:
            await db.execute(update(SportTraining).where(
                SportTraining.organization_id == staff.organization_id,
                SportTraining.coach_id == staff.id,
            ).values(coach=name))
        staff.name = name
        if title is not None:
            staff.role = title.strip() or "Тренер"
        if experience is not None:
            staff.experience = experience.strip()
        if tags is not None:
            staff.tags = tags.strip()
    else:
        staff.display_name = name
    if about is not None:
        staff.bio = about.strip()

    original_url = staff.photo_url
    uploaded_url = None
    if photo is not None:
        try:
            uploaded_url = await save_image(photo, "sport-staff")
        except UploadError as exc:
            raise HTTPException(400, str(exc)) from exc
        staff.photo_url = uploaded_url
    elif remove_photo:
        staff.photo_url = None
    try:
        await db.commit()
    except Exception:
        if uploaded_url:
            delete_stored(uploaded_url)
        raise
    if original_url and original_url != staff.photo_url and "/sport-staff/" in original_url:
        delete_stored(original_url)


@router.post("/organizations/{slug}/staff")
async def add_sport_staff(
    request: Request,
    slug: str,
    phone: str = Form(...),
    name: str = Form(...),
    role: str = Form(...),
    contact_phone: str | None = Form(None, max_length=24),
    individual_contact: bool | None = Form(None),
    about: str | None = Form(None, max_length=4000),
    title: str | None = Form(None, max_length=160),
    experience: str | None = Form(None, max_length=160),
    tags: str | None = Form(None, max_length=300),
    photo: UploadFile | None = File(None),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    user, membership, _ = await _gym_access(request, db, organization.id)
    if role not in {"admin", "manager", "trainer", "owner"}:
        raise HTTPException(status_code=400, detail="Допустимые роли: owner, manager, admin или trainer")
    if role == "trainer" and not _can_assign_sport_permissions(membership):
        raise HTTPException(403, "Карточки тренеров на сайте редактирует владелец клуба")
    if not _can_sport(membership, _SPORT_STAFF_PERMISSIONS[role]):
        raise HTTPException(403, "Нет прав для добавления сотрудника с этой ролью")
    normalized_phone = try_normalize_phone(phone)
    name = name.strip()
    if normalized_phone is None or len(name) < 2 or len(name) > 160:
        raise HTTPException(status_code=400, detail="Проверьте имя и номер телефона")
    if normalized_phone == user.phone and role != "trainer":
        raise HTTPException(status_code=400, detail="Нельзя добавить себя отдельным сотрудником")

    staff_user = (await db.execute(
        select(User).where(User.phone == normalized_phone)
    )).scalar_one_or_none()
    credentials = None
    if staff_user is not None and not staff_user.is_active:
        raise HTTPException(409, "Аккаунт с этим номером неактивен")
    if staff_user is None:
        password = secrets.token_urlsafe(12)
        staff_user = User(
            phone=normalized_phone,
            full_name=name,
            hashed_password=get_password_hash(password),
            role=UserRole.CLIENT,
            is_active=True,
            is_guest=True,
        )
        db.add(staff_user)
        await db.flush()
        credentials = {"name": name, "login": normalized_phone, "password": password}
    elif staff_user.is_guest and not staff_user.full_name:
        staff_user.full_name = name

    if role in ("admin", "manager", "owner"):
        existing = await db.scalar(
            select(SportGymMember).where(
                SportGymMember.organization_id == organization.id,
                SportGymMember.user_id == staff_user.id,
            ).with_for_update()
        )
        if existing is not None and existing.is_active:
            raise HTTPException(status_code=409, detail="Сотрудник уже состоит в команде клуба")
        if existing is not None and existing.is_creator and role != "owner":
            raise HTTPException(403, "Нельзя изменить роль создателя")
        if role == "owner":
            perms = dict(SPORT_OWNER_PERMISSIONS)
        elif role == "manager":
            perms = dict(SPORT_MANAGER_PERMISSIONS)
        else:
            perms = dict(SPORT_ADMIN_PERMISSIONS)
        if membership and membership.role != "owner" and not membership.is_creator:
            actor_permissions = _sport_permissions(membership)
            perms = {key: allowed and actor_permissions[key] for key, allowed in perms.items()}
        if existing is not None:
            staff = existing
            staff.role = role
            staff.permissions = perms
            staff.is_active = True
        else:
            staff = SportGymMember(
                organization_id=organization.id,
                user_id=staff_user.id,
                role=role,
                permissions=perms,
                is_active=True,
                is_creator=False,
            )
            db.add(staff)
        if role == "owner" and staff_user.role == UserRole.CLIENT:
            staff_user.role = UserRole.BUSINESS
    else:
        existing = await db.scalar(
            select(SportCoach).where(
                SportCoach.organization_id == organization.id,
                SportCoach.user_id == staff_user.id,
            ).with_for_update()
        )
        if existing is not None and existing.is_active:
            raise HTTPException(status_code=409, detail="Сотрудник уже состоит в команде клуба")
        if existing is not None:
            staff = existing
            staff.is_active = True
        else:
            unassigned_coach = (await db.execute(
                select(SportCoach).where(
                    SportCoach.organization_id == organization.id,
                    SportCoach.name == name,
                    SportCoach.user_id.is_(None),
                    SportCoach.is_active.is_(True),
                ).order_by(SportCoach.id).limit(1).with_for_update()
            )).scalar_one_or_none()
            if unassigned_coach is not None:
                staff = unassigned_coach
                staff.user_id = staff_user.id
            else:
                last_position = await db.scalar(select(func.max(SportCoach.sort_order)).where(
                    SportCoach.organization_id == organization.id,
                    SportCoach.is_active.is_(True),
                ))
                staff = SportCoach(
                    organization_id=organization.id,
                    user_id=staff_user.id,
                    name=name,
                    role="Тренер",
                    sort_order=0 if last_position is None else last_position + 1,
                    is_active=True,
                )
                db.add(staff)
    await _save_sport_staff_profile(
        db, staff, name=name, contact_phone=contact_phone, individual_contact=individual_contact, about=about, title=title,
        experience=experience, tags=tags, photo=photo,
    )
    return JSONResponse({
        "ok": True, "role": role, "name": name, "member": _sport_staff_card(staff, staff_user.phone),
        "credentials": credentials,
    }, headers={"Cache-Control": "no-store"})


@router.put("/organizations/{slug}/staff/{role}/{staff_id}")
async def update_sport_staff(
    request: Request,
    slug: str,
    role: str,
    staff_id: int,
    name: str = Form(..., min_length=2, max_length=160),
    contact_phone: str = Form("", max_length=24),
    individual_contact: bool | None = Form(None),
    about: str = Form("", max_length=4000),
    title: str = Form("", max_length=160),
    experience: str = Form("", max_length=160),
    tags: str = Form("", max_length=300),
    photo: UploadFile | None = File(None),
    remove_photo: bool = Form(False),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    user, membership, _ = await _gym_access(request, db, organization.id)
    if role not in _SPORT_STAFF_PERMISSIONS or not _can_sport(membership, _SPORT_STAFF_PERMISSIONS[role]):
        raise HTTPException(403, "Нет прав для изменения сотрудника с этой ролью")
    if role == "trainer" and not _can_assign_sport_permissions(membership):
        raise HTTPException(403, "Карточки тренеров на сайте редактирует владелец клуба")
    name = name.strip()
    if len(name) < 2:
        raise HTTPException(400, "Укажите имя сотрудника")
    if role == "trainer":
        query = select(SportCoach).where(SportCoach.id == staff_id, SportCoach.organization_id == organization.id,
                                         SportCoach.is_active.is_(True))
    elif role in {"admin", "manager", "owner"}:
        query = select(SportGymMember).where(SportGymMember.id == staff_id, SportGymMember.organization_id == organization.id,
                                             SportGymMember.is_active.is_(True), SportGymMember.role == role)
    else:
        raise HTTPException(400, "Недопустимая роль сотрудника")
    staff = await db.scalar(query.with_for_update())
    if staff is None:
        raise HTTPException(404, "Сотрудник не найден")
    if isinstance(staff, SportGymMember) and not _can_manage_sport_member(membership, staff):
        raise HTTPException(403, "Недостаточно прав для изменения этого сотрудника")
    credentials = None
    if isinstance(staff, SportCoach) and staff.user_id is None and contact_phone.strip():
        normalized_phone = try_normalize_phone(contact_phone)
        if normalized_phone is None:
            raise HTTPException(400, "Проверьте номер телефона для входа")
        staff_user = await db.scalar(select(User).where(User.phone == normalized_phone).with_for_update())
        if staff_user is not None and not staff_user.is_active:
            raise HTTPException(409, "Аккаунт с этим номером неактивен")
        if staff_user is not None:
            already_linked = await db.scalar(select(SportCoach.id).where(
                SportCoach.organization_id == organization.id,
                SportCoach.user_id == staff_user.id,
                SportCoach.is_active.is_(True),
                SportCoach.id != staff.id,
            ))
            if already_linked is not None:
                raise HTTPException(409, "Этот номер уже привязан к другому тренеру клуба")
        else:
            password = secrets.token_urlsafe(12)
            staff_user = User(
                phone=normalized_phone,
                full_name=name,
                hashed_password=get_password_hash(password),
                role=UserRole.CLIENT,
                is_active=True,
                is_guest=True,
            )
            db.add(staff_user)
            await db.flush()
            credentials = {"name": name, "login": normalized_phone, "password": password}
        staff.user_id = staff_user.id
    account_phone = await db.scalar(select(User.phone).where(User.id == staff.user_id)) if staff.user_id is not None else None
    await _save_sport_staff_profile(
        db, staff, name=name, contact_phone=contact_phone, individual_contact=individual_contact, about=about, title=title,
        experience=experience, tags=tags, photo=photo, remove_photo=remove_photo,
    )
    return JSONResponse({
        "ok": True, "member": _sport_staff_card(staff, account_phone),
        "credentials": credentials,
    }, headers={"Cache-Control": "no-store"})


@router.delete("/organizations/{slug}/staff/{role}/{staff_id}")
async def remove_sport_staff(
    request: Request,
    slug: str,
    role: str,
    staff_id: int,
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if role not in {"admin", "manager", "trainer", "owner"} or not _can_sport(membership, _SPORT_STAFF_PERMISSIONS[role]):
        raise HTTPException(403, "Нет прав для удаления сотрудника с этой ролью")
    if role == "trainer" and not _can_assign_sport_permissions(membership):
        raise HTTPException(403, "Карточки тренеров на сайте редактирует владелец клуба")
    if role in ("admin", "manager", "owner"):
        staff = (await db.execute(
            select(SportGymMember).where(
                SportGymMember.id == staff_id,
                SportGymMember.organization_id == organization.id,
                SportGymMember.role == role,
            ).with_for_update()
        )).scalar_one_or_none()
        if staff is not None:
            if not _can_manage_sport_member(membership, staff):
                raise HTTPException(403, "Недостаточно прав для удаления этого сотрудника")
            staff.is_active = False
    elif role == "trainer":
        staff = (await db.execute(
            select(SportCoach).where(
                SportCoach.id == staff_id,
                SportCoach.organization_id == organization.id,
            )
        )).scalar_one_or_none()
        if staff is not None:
            staff.is_active = False
            await db.execute(update(SportTraining).where(
                SportTraining.organization_id == organization.id, SportTraining.coach_id == staff.id,
            ).values(is_active=False))
    else:
        raise HTTPException(status_code=400, detail="Недопустимая роль сотрудника")
    if staff is None:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    await db.commit()
    staff_name = getattr(staff, "name", "")
    return {"ok": True, "role": role, "name": staff_name}


@router.post("/organizations/{slug}/manage/coaches/{coach_id}/move")
async def move_sport_coach(
    request: Request,
    slug: str,
    coach_id: int,
    direction: str = Form(..., pattern="^(up|down)$"),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_assign_sport_permissions(membership) or not _can_sport(membership, "manage_coaches"):
        raise HTTPException(403, "Нет прав для изменения порядка тренеров")

    # Serialize reorder requests for this club before reading the current order.
    await db.execute(select(SportOrganization.id).where(SportOrganization.id == organization.id).with_for_update())
    coaches = (await db.scalars(select(SportCoach).where(
        SportCoach.organization_id == organization.id,
        SportCoach.is_active.is_(True),
    ).order_by(SportCoach.sort_order, SportCoach.id).with_for_update())).all()
    ids = [coach.id for coach in coaches]
    if coach_id not in ids:
        raise HTTPException(404, "Тренер не найден")
    index = ids.index(coach_id)
    destination = index + (-1 if direction == "up" else 1)
    if 0 <= destination < len(coaches):
        coaches[index], coaches[destination] = coaches[destination], coaches[index]
        for position, coach in enumerate(coaches):
            coach.sort_order = position
    order = [coach.id for coach in coaches]
    await db.commit()
    return {"order": order}


@router.put("/organizations/{slug}/manage/staff/{staff_id}/permissions")
async def update_sport_staff_permissions(
    request: Request,
    slug: str,
    staff_id: int,
    permissions: dict[str, bool] = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, actor, _ = await _gym_access(request, db, organization.id)
    if not _can_assign_sport_permissions(actor):
        raise HTTPException(403, "Распределять права может владелец клуба")
    if permissions.keys() - (set(SPORT_PERMISSION_KEYS) - {"manage_owners"}):
        raise HTTPException(422, "Переданы недоступные права")
    staff = await db.scalar(select(SportGymMember).where(
        SportGymMember.id == staff_id,
        SportGymMember.organization_id == organization.id,
        SportGymMember.is_active.is_(True),
    ).with_for_update())
    if staff is None:
        raise HTTPException(404, "Сотрудник не найден")
    if staff.is_creator or staff.role == "owner":
        raise HTTPException(403, "Права владельца защищены")
    previous = _sport_permissions(staff)
    finance_defaults = {}
    if "view_finances" in permissions:
        for key in ("confirm_payments", "issue_memberships"):
            if key not in permissions and previous[key] == previous["view_finances"]:
                finance_defaults[key] = permissions["view_finances"]
    staff.permissions = {**(staff.permissions or {}), **finance_defaults, **permissions}
    staff_user = await db.get(User, staff.user_id)
    result = _sport_staff_card(staff, staff_user.phone, staff_user.full_name)
    await db.commit()
    return {"member": result}


async def _checkout_club(request: Request, db: AsyncSession, slug: str):
    club = await _organization(db, slug)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    user = await get_current_user_from_cookie(request, db)
    if user is None or user.is_guest:
        raise HTTPException(401, "Войдите в аккаунт")
    return club, user


@router.post("/organizations/{slug}/account/participants")
async def add_sport_participant(request: Request, slug: str, data: SportParticipantInput, db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    name = data.name.strip()
    if len(name) < 2 or (data.kind == "child" and data.age is None):
        raise HTTPException(400, "Укажите ФИО и возраст ребёнка")
    participant_id = await _sport_participant(
        db, club, user, data.kind, name, data.age if data.kind == "child" else None,
        child_key=(data.request_key or uuid4()) if data.kind == "child" else None,
    )
    person = await db.get(SportParticipant, participant_id)
    for key in ("age", "height_cm", "weight_kg"):
        if key in data.model_fields_set:
            setattr(person, key, getattr(data, key))
    await db.commit()
    return {"id": participant_id}


@router.put("/organizations/{slug}/account/participants/{participant_id}")
async def edit_sport_participant(request: Request, slug: str, participant_id: int, data: SportParticipantInput,
                                 db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    person = await db.scalar(select(SportParticipant).where(
        SportParticipant.id == participant_id, SportParticipant.organization_id == club.id,
        SportParticipant.user_id == user.id, SportParticipant.kind == data.kind,
    ).with_for_update())
    if person is None:
        raise HTTPException(404, "Участник не найден")
    if len(data.name.strip()) < 2 or (person.kind == "child" and data.age is None):
        raise HTTPException(400, "Укажите ФИО и возраст ребёнка")
    person.name = data.name.strip()
    for key in ("age", "height_cm", "weight_kg"):
        if key in data.model_fields_set:
            setattr(person, key, getattr(data, key))
    await db.commit()
    return {"id": person.id}


def _sport_checkout_parts_payload(parts):
    return [{"month": month, **parts[month]} for month in sorted(parts)]


def _sport_participant_month_payments(club_id, person_id, plan_id, first_month, last_month):
    return (
        select(SportPayment, SportClientMembership.starts_on)
        .join(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
        .where(
            SportPayment.organization_id == club_id,
            SportClientMembership.participant_id == person_id,
            or_(SportPayment.valid_until.is_not(None), SportPayment.plan_id == plan_id),
            SportPayment.status.in_(("pending", "paid")),
            _sport_payment_months(first_month, last_month)[0],
        )
    )


async def _promotion_club(request, db, slug):
    club = await _organization(db, slug, published_only=False)
    if club is None or slug != "sparta":
        raise HTTPException(404, "Раздел недоступен")
    _, member, _ = await _gym_access(request, db, club.id)
    if not _can_sport(member, "manage_promotions"):
        raise HTTPException(403, "Нет права управлять акциями")
    return club


@router.get("/organizations/{slug}/promotions")
async def public_promotions(slug: str, db: AsyncSession = Depends(get_db)):
    club = await _organization(db, slug)
    if club is None or slug != "sparta":
        return []
    today = datetime.now(sport_club_timezone(club)).date()
    rows = await db.scalars(select(SportPromotion).where(SportPromotion.organization_id == club.id, SportPromotion.code.is_(None)))
    return [{key: row.terms[key] for key in ("name", "description", "plans", "variants", "ends")}
            for row in rows if row.terms["published"] and promotion_state(row.terms, today) == "Действует"]


@router.get("/organizations/{slug}/manage/promotions")
async def manage_promotions(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    club = await _promotion_club(request, db, slug)
    today = datetime.now(sport_club_timezone(club)).date()
    rows = await db.scalars(select(SportPromotion).where(SportPromotion.organization_id == club.id).order_by(SportPromotion.id))
    return [{"id": row.id, **row.terms, "status": promotion_state(row.terms, today)} for row in rows]


@router.post("/organizations/{slug}/manage/promotions")
async def save_promotion(request: Request, slug: str, data: PromotionTerms, offer_id: int | None = None,
                         db: AsyncSession = Depends(get_db)):
    club = await _promotion_club(request, db, slug)
    if data.plans:
        plans = await db.scalars(select(SportMembershipPlan).where(SportMembershipPlan.organization_id == club.id,
                                                                   SportMembershipPlan.code.in_(data.plans)))
        allowed = {p.code for p in plans if _sport_plan_kind(p) == "group" and "сертификат" not in p.name.lower()}
        if set(data.plans) != allowed:
            raise HTTPException(422, "Выберите тарифы этого клуба")
    if offer_id:
        row = await db.scalar(select(SportPromotion).where(SportPromotion.organization_id == club.id,
                                                           SportPromotion.id == offer_id).with_for_update())
        if row is None:
            raise HTTPException(404, "Предложение не найдено")
    else:
        row = SportPromotion(organization_id=club.id)
        db.add(row)
    row.code, row.terms = data.code, data.model_dump(mode="json")
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Такой код уже существует")
    return {"id": row.id}


async def _assignment_choices(db, club_id, rules=None):
    rows = (await db.execute(select(SportCoach.id, SportCoach.name, SportVenue.id, SportVenue.address)
        .select_from(SportTraining).join(SportCoach, SportCoach.id == SportTraining.coach_id)
        .join(SportVenue, SportVenue.id == SportTraining.venue_id)
        .where(SportTraining.organization_id == club_id, SportCoach.organization_id == club_id,
               SportVenue.organization_id == club_id, SportTraining.is_active, SportCoach.is_active, SportVenue.is_active)
        .distinct().order_by(SportCoach.name, SportCoach.id, SportVenue.address, SportVenue.id))).all()
    return [{"coachId": c, "coach": name, "venueId": v, "gym": address} for c, name, v, address in rows
            if (not rules or not rules.get("coaches") or c in rules["coaches"]) and
               (not rules or not rules.get("venues") or v in rules["venues"])]


@router.get("/organizations/{slug}/membership-assignments")
async def membership_assignments(slug: str, plan_code: str | None = None, db: AsyncSession = Depends(get_db)):
    club = await _organization(db, slug)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    plan = None
    if plan_code:
        plan = await db.scalar(select(SportMembershipPlan).where(SportMembershipPlan.organization_id == club.id,
                               SportMembershipPlan.code == plan_code, SportMembershipPlan.is_active))
        if plan is None:
            raise HTTPException(404, "Тариф недоступен")
    return await _assignment_choices(db, club.id, plan.checkout_settings if plan else None)


async def _monthly_checkout_quote(db, club, plan_code, person_id=None, billing_period=None, refresh_payment_id=None,
                                  coach_id=None, venue_id=None, lessons=None, promo_code="", issuing=False,
                                  calculation_day=None, start_date: date | None = None, public_checkout=False):
    plan = await db.scalar(select(SportMembershipPlan).where(
        SportMembershipPlan.organization_id == club.id, SportMembershipPlan.code == plan_code,
        SportMembershipPlan.is_active.is_(True),
    ).with_for_update(read=True))
    if plan is None or _sport_plan_kind(plan) != "group" or "сертификат" in plan.name.lower():
        raise HTTPException(404, "Абонемент недоступен")
    config = _sport_payment_settings(club)
    rules = plan.checkout_settings or {}
    club_today = datetime.now(sport_club_timezone(club)).date()
    choose_start_date = club.slug == "sparta" and rules.get("choose_start_date") and refresh_payment_id is None
    if public_checkout and choose_start_date and person_id is not None and start_date is None:
        raise HTTPException(422, "Выберите дату тренировки")
    if start_date is not None:
        if not choose_start_date or person_id is None:
            raise HTTPException(422, "Выбор даты недоступен для этого оформления")
        if start_date < club_today or start_date > date.max - timedelta(days=3650):
            raise HTTPException(422, "Выберите доступную дату начала")
    today = start_date or calculation_day or club_today
    if refresh_payment_id is not None:
        original = await db.scalar(select(SportPayment)
            .join(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
            .where(SportPayment.id == refresh_payment_id, SportPayment.organization_id == club.id,
                   SportClientMembership.participant_id == person_id, SportPayment.plan_id == plan.id)
            .with_for_update(of=SportPayment))
        if original is None:
            raise HTTPException(404, "Счёт не найден")
        if any(part.get("manualAdjustment") for part in (original.period_parts or {}).values()):
            raise HTTPException(409, "Сумма согласована клубом. Для обновления счёта обратитесь к администратору")
        if original.status != "pending" or original.review_requested_at is not None or not original.due_date or original.due_date >= today:
            raise HTTPException(409, "Счёт уже обновлён, оплачен или передан на проверку")
    include_next = None if billing_period is None else billing_period == "current_and_next"
    parts = membership_checkout_parts(plan.price, today, config, include_next=include_next) if _sport_plan_monthly(plan) else {
        today.strftime("%Y-%m"): {
            "kind": "single", "amount": f"{plan.price:.2f}", "startsOn": today.isoformat(),
            "endsOn": None, "dueDate": None, "basePrice": f"{plan.price:.2f}",
        }
    }
    assigned = rules.get("assignment", club.slug == "sparta" and plan.code != "unlimited")
    variants = rules.get("variants", [3, 6, 8, 12] if club.slug == "sparta" and plan.code == "base" else [])
    package = bool(variants)
    duration_days = rules.get("duration_days")
    if duration_days:
        ends = today + timedelta(days=duration_days - 1)
        parts[today.strftime("%Y-%m")]["endsOn"] = ends.isoformat()
    if (coach_id or venue_id) and not assigned or lessons is not None and not package:
        raise HTTPException(422, "Выбранные условия недоступны для тарифа")
    if assigned and (person_id or coach_id or venue_id):
        choices = await _assignment_choices(db, club.id, rules)
        assignment = next((row for row in choices if row["coachId"] == coach_id and row["venueId"] == venue_id), None)
        if assignment is None:
            raise HTTPException(422, "Выберите доступного тренера и зал")
    else:
        assignment = None
    if package:
        base_lessons = rules.get("base_lessons", 12)
        if billing_period == "current_and_next" or (person_id or lessons is not None) and lessons not in variants:
            raise HTTPException(422, "Выберите количество занятий за текущий месяц")
        count = lessons or max(variants)
        base_lessons = rules.get("base_lessons", 12)
        amount = (Decimal(plan.price) * count / base_lessons).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        ends = today + timedelta(days=duration_days - 1) if duration_days else today.replace(day=monthrange(today.year, today.month)[1])
        parts = {today.strftime("%Y-%m"): {"kind": "package", "lessons": count, "amount": str(amount),
                 "basePrice": f"{plan.price:.2f}", "baseLessons": base_lessons, "startsOn": today.isoformat(), "endsOn": ends.isoformat(), "dueDate": None}}
    if assignment:
        for part in parts.values():
            part["assignment"] = assignment
    if person_id is not None and not package:
        existing_payments = (_sport_participant_month_payments(club.id, person_id, plan.id, min(parts), max(parts))
            if _sport_plan_monthly(plan) else
            select(SportPayment, SportClientMembership.starts_on)
            .join(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
            .where(SportPayment.organization_id == club.id, SportPayment.plan_id == plan.id,
                   SportClientMembership.participant_id == person_id,
                   SportPayment.month == today.strftime("%Y-%m"), SportPayment.status.in_(("pending", "paid"))))
        if start_date is not None and duration_days == 1:
            existing_payments = existing_payments.where(SportClientMembership.starts_on == start_date)
        payments = (await db.execute(existing_payments.order_by(SportPayment.id))).all()
        payments = [(p, start) for p, start in payments if not any(part.get("kind") == "package" for part in (p.period_parts or {}).values())]
        for payment, _ in payments:
            if payment.status == "paid":
                for month in payment.period_parts or {payment.month: None}:
                    parts.pop(month, None)
        for payment, starts in payments:
            if payment.id == refresh_payment_id:
                continue
            if payment.status != "pending" or not parts.keys() & (payment.period_parts or {payment.month: None}).keys():
                continue
            if refresh_payment_id is not None:
                raise HTTPException(409, "На этот период уже есть другой счёт")
            if payment.plan_id != plan.id:
                raise HTTPException(409, "На этот период уже выставлена оплата другого абонемента")
            return plan, today, {
                "amount": f"{payment.amount:.2f}", "startsOn": starts.isoformat(),
                "endsOn": payment.valid_until.isoformat() if payment.valid_until else None,
                "dueDate": payment.due_date.isoformat() if payment.due_date else None,
                "paymentId": str(payment.id),
                "parts": _sport_checkout_parts_payload(payment.period_parts or {}),
            }, payment
    if not parts:
        raise HTTPException(409, "Абонемент на эти месяцы уже оплачен")
    if person_id or promo_code:
        await discount_parts(db, club, plan, person_id, club_today, parts, promo_code, refresh_payment_id, issuing)
    breakdown = _sport_checkout_parts_payload(parts)
    first, last = breakdown[0], breakdown[-1]
    total = sum(Decimal(part["amount"]) for part in breakdown)
    return plan, club_today if start_date is not None else today, {
        "amount": f"{total:.2f}", "startsOn": first["startsOn"], "endsOn": last["endsOn"],
        "dueDate": first["dueDate"], "parts": breakdown,
    }, None


@router.get("/organizations/{slug}/membership-quote/{plan_code}")
async def get_sport_membership_quote(
    request: Request, slug: str, plan_code: str, participant_id: int | None = Query(None, ge=1),
    billing_period: Literal["current", "current_and_next"] | None = None,
    promo_code: str = Query("", max_length=64),
    start_date: date | None = None,
    coach_id: int | None = Query(None, ge=1), venue_id: int | None = Query(None, ge=1),
    lessons: int | None = Query(None, ge=1, le=1000), refresh_payment_id: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
):
    club = await _organization(db, slug)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    if participant_id is not None:
        _, user = await _checkout_club(request, db, slug)
        person_id = await db.scalar(select(SportParticipant.id).where(
            SportParticipant.id == participant_id, SportParticipant.organization_id == club.id,
            SportParticipant.user_id == user.id,
        ))
        if person_id is None:
            raise HTTPException(404, "Участник не найден")
    if refresh_payment_id is not None and participant_id is None:
        raise HTTPException(400, "Выберите участника")
    _, _, quote, _ = await _monthly_checkout_quote(
        db, club, plan_code, participant_id, billing_period, refresh_payment_id,
        coach_id, venue_id, lessons, promo_code, start_date=start_date, public_checkout=True,
    )
    return quote


@router.post("/organizations/{slug}/account/memberships")
async def checkout_sport_membership(request: Request, slug: str, data: SportMembershipCheckout,
                                    db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    if data.request_key:
        await db.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended(f"sport-payment:{club.id}:{data.request_key}", 0))))
    person = await db.scalar(select(SportParticipant).where(
        SportParticipant.id == data.participant_id,
        SportParticipant.organization_id == club.id, SportParticipant.user_id == user.id,
    ).with_for_update())
    if person is None:
        raise HTTPException(404, "Участник не найден")
    if data.request_key:
        prior = await db.scalar(select(SportPayment).where(SportPayment.organization_id == club.id,
                                SportPayment.request_key == str(data.request_key)))
        if prior:
            membership = await db.get(SportClientMembership, prior.membership_id) if prior.membership_id else None
            if (not membership or membership.participant_id != person.id or prior.client_id != user.id or prior.created_by_id is not None
                    or data.expected.get("parts") != _sport_checkout_parts_payload(prior.period_parts or {})):
                raise HTTPException(409, "Этот запрос уже использован для другого счёта")
            return {"payment": _sport_payment_card(prior, club)}
    if data.lessons is not None and not data.request_key:
        raise HTTPException(422, "Для пакета нужен идентификатор покупки")
    plan, today, quote, existing = await _monthly_checkout_quote(db, club, data.plan_code, person.id, data.billing_period, data.refresh_payment_id,
                                                            data.coach_id, data.venue_id, data.lessons, data.promo_code,
                                                            issuing=True, start_date=data.start_date, public_checkout=True)
    if existing:
        return {"payment": _sport_payment_card(existing, club)}
    if data.expected != quote:
        raise HTTPException(409, {"message": "Сумма или период изменились", "quote": quote})
    starts_on = date.fromisoformat(quote["startsOn"])
    ends_on = date.fromisoformat(quote["endsOn"]) if quote["endsOn"] else None
    due_date = date.fromisoformat(quote["dueDate"]) if quote["dueDate"] else None
    parts = {part["month"]: {key: value for key, value in part.items() if key != "month"} for part in quote["parts"]}
    if data.refresh_payment_id is not None:
        payment = await db.get(SportPayment, data.refresh_payment_id)
        membership = await db.get(SportClientMembership, payment.membership_id)
        membership.starts_on, membership.ends_on = starts_on, ends_on
        payment.amount = Decimal(quote["amount"])
        payment.payment_date, payment.month, payment.period_parts = today, quote["parts"][0]["month"], parts
        payment.due_date, payment.valid_until = due_date, ends_on
        await db.commit()
        return {"payment": _sport_payment_card(payment, club)}
    membership = SportClientMembership(participant_id=person.id, plan_id=plan.id, plan_name=plan.name,
                                      starts_on=starts_on, ends_on=ends_on)
    db.add(membership)
    await db.flush()
    payment = SportPayment(organization_id=club.id, client_id=user.id, membership_id=membership.id,
                           plan_id=plan.id, member_name=person.name, plan_name=plan.name,
                           amount=Decimal(quote["amount"]), payment_date=today, month=quote["parts"][0]["month"],
                           request_key=str(data.request_key) if data.request_key else None, period_parts=parts,
                           due_date=due_date, valid_until=ends_on, status="pending")
    db.add(payment)
    await db.commit()
    return {"payment": _sport_payment_card(payment, club)}


class SportGiftCheckout(BaseModel):
    plan_code: str = Field(min_length=1, max_length=64)
    request_key: UUID
    buyer_name: str = Field(min_length=2, max_length=100)
    buyer_phone: str = Field(min_length=10, max_length=24)
    giver_name: str = Field(min_length=2, max_length=100)
    recipient_name: str = Field(min_length=2, max_length=100)
    anonymous: bool = False
    pd_consent: bool


def _gift_order_card(order: SportGiftOrder, payment: SportPayment, club: SportOrganization) -> dict:
    return {
        "payment": _sport_payment_card(payment, club),
        **({"certificateCode": order.certificate_code} if club.slug == "sparta" and payment.status == "paid" else {}),
        "gift": {"recipient": order.recipient_name, "anonymous": order.anonymous,
                 "giver": None if order.anonymous else order.giver_name},
        "paymentSettings": _sport_payment_settings(club),
    }


@router.get("/organizations/{slug}/certificates/{code}")
async def verify_sport_certificate(slug: str, code: UUID, db: AsyncSession = Depends(get_db)):
    club = await _organization(db, slug)
    paid = club and club.slug == "sparta" and await db.scalar(select(SportPayment.id).join(SportGiftOrder,
        SportGiftOrder.payment_id == SportPayment.id).where(SportGiftOrder.certificate_code == str(code),
        SportPayment.organization_id == club.id, SportPayment.status == "paid"))
    return {"status": "Действителен" if paid else "Недействителен"}


@router.get("/organizations/{slug}/account/gifts/{payment_id}/card.pdf")
async def download_sport_certificate(request: Request, slug: str, payment_id: int, db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    row = (await db.execute(select(SportGiftOrder, SportPayment).join(SportPayment, SportPayment.id == SportGiftOrder.payment_id)
        .where(SportPayment.id == payment_id, SportPayment.organization_id == club.id,
               SportGiftOrder.buyer_id == user.id, SportPayment.status == "paid"))).one_or_none()
    if not row or slug != "sparta":
        raise HTTPException(404, "Сертификат не найден")
    gift, payment = row
    rows = [("Клуб", club.name), ("Кому", gift.recipient_name)]
    if not gift.anonymous:
        rows.append(("От кого", gift.giver_name))
    rows.extend([("Тариф", payment.plan_name), ("Код проверки", gift.certificate_code)])
    return Response(table_pdf("Подарочный сертификат", rows), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="certificate.pdf"', "Cache-Control": "private, no-store"})


@router.post("/organizations/{slug}/account/gifts")
async def checkout_sport_gift(request: Request, slug: str, data: SportGiftCheckout,
                              db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    existing = await db.scalar(select(SportGiftOrder).where(SportGiftOrder.request_key == str(data.request_key)))
    if existing is not None:
        payment = await db.get(SportPayment, existing.payment_id)
        if existing.buyer_id != user.id or payment.organization_id != club.id:
            raise HTTPException(409, "Заказ уже существует")
        return _gift_order_card(existing, payment, club)
    plan = await db.scalar(select(SportMembershipPlan).where(
        SportMembershipPlan.organization_id == club.id,
        SportMembershipPlan.code == data.plan_code,
        SportMembershipPlan.is_active.is_(True),
    ))
    if plan is None or "сертификат" not in plan.name.lower():
        raise HTTPException(404, "Подарочный сертификат не найден")
    if not data.pd_consent:
        raise HTTPException(400, "Нужно согласие на обработку контактных данных")
    buyer_phone = try_normalize_phone(data.buyer_phone)
    if buyer_phone is None:
        raise HTTPException(400, "Проверьте контактный телефон")
    today = datetime.now(sport_club_timezone(club)).date()
    payment = SportPayment(
        organization_id=club.id, client_id=user.id, plan_id=plan.id,
        member_name=data.recipient_name.strip(), plan_name=plan.name,
        amount=plan.price, payment_date=today, month=today.strftime("%Y-%m"),
        status="pending", method="gift",
    )
    db.add(payment)
    await db.flush()
    order = SportGiftOrder(
        payment_id=payment.id, request_key=str(data.request_key), buyer_id=user.id,
        buyer_name=data.buyer_name.strip(), buyer_phone=buyer_phone,
        giver_name=data.giver_name.strip(), recipient_name=data.recipient_name.strip(),
        anonymous=data.anonymous,
    )
    db.add(order)
    await db.commit()
    return _gift_order_card(order, payment, club)


@router.get("/organizations/{slug}/account/gifts/{payment_id}")
async def get_sport_gift(request: Request, slug: str, payment_id: int,
                         db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    order = await db.scalar(select(SportGiftOrder).join(SportPayment, SportPayment.id == SportGiftOrder.payment_id)
        .where(SportGiftOrder.payment_id == payment_id, SportGiftOrder.buyer_id == user.id,
               SportPayment.organization_id == club.id))
    if order is None:
        raise HTTPException(404, "Заказ не найден")
    return _gift_order_card(order, await db.get(SportPayment, payment_id), club)


@router.post("/organizations/{slug}/account/gifts/{payment_id}/review")
async def review_sport_gift(request: Request, slug: str, payment_id: int,
                            db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    order = await db.scalar(select(SportGiftOrder).join(SportPayment, SportPayment.id == SportGiftOrder.payment_id)
        .where(SportGiftOrder.payment_id == payment_id, SportGiftOrder.buyer_id == user.id,
               SportPayment.organization_id == club.id))
    if order is None:
        raise HTTPException(404, "Заказ не найден")
    payment = await db.get(SportPayment, payment_id, with_for_update=True)
    if payment.status == "pending" and payment.review_requested_at is None:
        payment.review_requested_at = datetime.now(timezone.utc)
        await db.commit()
    return _gift_order_card(order, payment, club)


@router.post("/organizations/{slug}/account/payments/{payment_id}/review")
async def request_sport_payment_review(request: Request, slug: str, payment_id: int,
                                       expected_amount: Decimal | None = Query(None, ge=0),
                                       db: AsyncSession = Depends(get_db)):
    club, user = await _checkout_club(request, db, slug)
    payment = await db.scalar(select(SportPayment).join(
        SportClientMembership, SportClientMembership.id == SportPayment.membership_id,
    ).join(SportParticipant, SportParticipant.id == SportClientMembership.participant_id).where(
        SportPayment.id == payment_id, SportPayment.organization_id == club.id, SportParticipant.user_id == user.id,
    ).with_for_update(of=SportPayment))
    if payment is None:
        raise HTTPException(404, "Оплата не найдена")
    if payment.status == "pending" and payment.review_requested_at is None:
        if ((expected_amount is not None or any(part.get("manualAdjustment") for part in (payment.period_parts or {}).values()))
                and expected_amount != Decimal(str(payment.amount))):
            raise HTTPException(409, "Сумма счёта изменилась. Обновите страницу и проверьте сумму")
        payment.review_requested_at = datetime.now(timezone.utc)
        await db.commit()
    return {"payment": _sport_payment_card(payment, club)}


@router.get("/organizations/{slug}/manage/membership-quote/{plan_code}")
async def staff_membership_quote(request: Request, slug: str, plan_code: str, participant_id: int, month: date,
                                coach_id: int | None = None, venue_id: int | None = None, lessons: int | None = None,
                                promo_code: str = Query("", max_length=64), db: AsyncSession = Depends(get_db)):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    _, member, _ = await _gym_access(request, db, club.id)
    if not _can_sport(member, "issue_memberships"):
        raise HTTPException(403, "Нет права оформлять абонементы")
    participant = await db.get(SportParticipant, participant_id)
    if not participant or participant.organization_id != club.id:
        raise HTTPException(404, "Участник клуба не найден")
    today = datetime.now(sport_club_timezone(club)).date()
    day = today if month.replace(day=1) == today.replace(day=1) else month.replace(day=1)
    _, _, quote, _ = await _monthly_checkout_quote(db, club, plan_code, participant_id, "current",
        coach_id=coach_id, venue_id=venue_id, lessons=lessons, promo_code=promo_code, calculation_day=day)
    return quote


@router.post("/organizations/{slug}/payments")
async def create_sport_payment(
    request: Request,
    slug: str,
    member_name: str = Form(...),
    plan_code: str = Form(...),
    month: str = Form(""),
    participant_id: int | None = Form(None),
    coach_id: int | None = Form(None), venue_id: int | None = Form(None), lessons: int | None = Form(None),
    promo_code: str = Form("", max_length=64), expected_amount: Decimal | None = Form(None),
    group_code: str | None = Form(None, max_length=64),
    paid_on: date | None = Form(None),
    method: str = Form("", max_length=80),
    request_key: UUID | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    user, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "issue_memberships"):
        raise HTTPException(status_code=403, detail="Нет прав для оформления абонементов")
    if paid_on and not _can_sport(membership, "confirm_payments"):
        raise HTTPException(403, "Нет прав для подтверждения оплаты")
    if paid_on and (participant_id is None or not method.strip()):
        raise HTTPException(422, "Выберите спортсмена и способ оплаты")
    plan = (await db.execute(
        select(SportMembershipPlan).where(
            SportMembershipPlan.organization_id == organization.id,
            SportMembershipPlan.code == plan_code,
            SportMembershipPlan.is_active.is_(True),
        )
    )).scalar_one_or_none()
    name = member_name.strip()
    if plan is None or (participant_id is None and not 2 <= len(name) <= 160):
        raise HTTPException(status_code=400, detail="Проверьте участника и тариф")
    if month and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(status_code=400, detail="Укажите месяц в формате ГГГГ-ММ")
    payment_settings = _sport_payment_settings(organization)
    today = datetime.now(sport_club_timezone(organization)).date()
    if paid_on and paid_on > today:
        raise HTTPException(400, "Дата поступления ещё не наступила")
    month = month or today.strftime("%Y-%m")
    if month.startswith("0000"):
        raise HTTPException(400, "Проверьте год")
    month_start = date.fromisoformat(f"{month}-01")
    key = str(request_key) if request_key else None
    if key:
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"sport-payment:{organization.id}:{key}", 0))))
        existing = (await db.execute(select(SportPayment, SportClientMembership.participant_id)
            .outerjoin(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
            .where(SportPayment.organization_id == organization.id, SportPayment.request_key == key))).one_or_none()
        if existing:
            payment, saved_participant_id = existing
            if (payment.created_by_id != user.id or payment.plan_id != plan.id or payment.month != month
                    or saved_participant_id != participant_id or (participant_id is None and payment.member_name != name)):
                raise HTTPException(409, "Эта форма уже была отправлена с другими данными")
            return {"ok": True, "payment": _sport_payment_card(payment, organization)}
    is_monthly = _sport_plan_monthly(plan)
    due_day = payment_settings.get("due_day")
    due_date = month_start.replace(day=due_day) if is_monthly and due_day else None
    valid_until = month_start.replace(day=monthrange(month_start.year, month_start.month)[1]) if is_monthly else None
    amount = plan.price
    starts_on = month_start
    part = {"kind": "full" if is_monthly else "single", "amount": f"{amount:.2f}", "basePrice": f"{plan.price:.2f}",
            "startsOn": starts_on.isoformat(), "endsOn": valid_until.isoformat() if valid_until else None,
            "dueDate": due_date.isoformat() if due_date else None}
    if (is_monthly and payment_settings.get("proration_method") and month == today.strftime("%Y-%m")
            and today.day >= (payment_settings.get("proration_start_day") or 11)):
        part = membership_checkout_parts(plan.price, today, payment_settings, include_next=False)[month]
        amount = Decimal(part["amount"])
        starts_on, valid_until = date.fromisoformat(part["startsOn"]), date.fromisoformat(part["endsOn"])
        due_date = date.fromisoformat(part["dueDate"]) if part["dueDate"] else None
    participant = None
    membership_id = None
    shared_checkout = (
        participant_id is not None and organization.slug == "sparta" and _sport_plan_kind(plan) == "group"
        and "сертификат" not in plan.name.lower()
        and (plan.checkout_settings is not None or plan.code in {"base", "unlimited"} or expected_amount is not None)
    )
    if participant_id is not None:
        participant = await db.scalar(select(SportParticipant).where(
            SportParticipant.id == participant_id, SportParticipant.organization_id == organization.id,
        ).with_for_update())
        if participant is None:
            raise HTTPException(404, "Участник клуба не найден")
        group = None
        if group_code:
            group = await db.scalar(select(SportTraining).where(
                SportTraining.organization_id == organization.id, SportTraining.code == group_code,
                SportTraining.is_active.is_(True),
            ))
            if group is None:
                raise HTTPException(400, "Группа клуба не найдена")
        duplicate = await db.scalar(select(SportClientMembership.id).where(
            SportClientMembership.participant_id == participant.id,
            SportClientMembership.plan_id == plan.id,
            SportClientMembership.starts_on.between(month_start, month_start.replace(day=monthrange(month_start.year, month_start.month)[1])),
        ).limit(1))
        if duplicate and not shared_checkout:
            raise HTTPException(409, "У участника уже есть этот абонемент на выбранный месяц")
        if is_monthly and not shared_checkout:
            covering = _sport_participant_month_payments(organization.id, participant.id, plan.id, month, month)
            covered = await db.scalar(covering.limit(1))
            if covered:
                raise HTTPException(409, "На выбранный месяц уже выставлена оплата")
        if shared_checkout:
            day = today if month == today.strftime("%Y-%m") else month_start
            _, _, quote, existing_invoice = await _monthly_checkout_quote(db, organization, plan.code, participant.id,
                "current", coach_id=coach_id, venue_id=venue_id, lessons=lessons, promo_code=promo_code,
                issuing=True, calculation_day=day)
            if existing_invoice:
                raise HTTPException(409, "У спортсмена уже есть счёт. Откройте его в журнале оплат")
            amount = Decimal(quote["amount"])
            if expected_amount is not None and expected_amount != amount:
                raise HTTPException(409, "Сумма изменилась. Обновите расчёт")
            part = {k: v for k, v in quote["parts"][0].items() if k != "month"}
            starts_on = date.fromisoformat(quote["startsOn"])
            valid_until = date.fromisoformat(quote["endsOn"]) if quote["endsOn"] else None
            due_date = date.fromisoformat(quote["dueDate"]) if quote["dueDate"] else None
        membership = SportClientMembership(
            participant_id=participant.id, plan_id=plan.id, training_id=group.id if group else None,
            plan_name=plan.name, starts_on=starts_on, ends_on=valid_until,
        )
        db.add(membership)
        await db.flush()
        membership_id = membership.id
    payment = SportPayment(
        organization_id=organization.id,
        member_name=participant.name if participant else name,
        client_id=participant.user_id if participant else None,
        membership_id=membership_id,
        plan_id=plan.id,
        plan_name=plan.name,
        amount=amount,
        payment_date=today,
        month=month,
        period_parts={month: part},
        due_date=due_date,
        valid_until=valid_until,
        status="paid" if paid_on else "pending",
        paid_at=datetime.combine(paid_on, time.min, tzinfo=sport_club_timezone(organization)) if paid_on else None,
        method=method.strip() if paid_on else "",
        created_by_id=user.id,
        request_key=key,
    )
    db.add(payment)
    await db.commit()
    return {"ok": True, "payment": _sport_payment_card(payment, organization)}


@router.put("/organizations/{slug}/payments/{payment_id}/participant")
async def link_sport_payment(
    request: Request, slug: str, payment_id: int, participant_id: int = Form(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "confirm_payments"):
        raise HTTPException(403, "Нет прав для сверки оплат")
    participant = await db.scalar(select(SportParticipant).where(
        SportParticipant.organization_id == organization.id, SportParticipant.id == participant_id,
    ).with_for_update())
    payment = await db.scalar(select(SportPayment).where(
        SportPayment.organization_id == organization.id, SportPayment.id == payment_id,
    ).with_for_update())
    if participant is None or payment is None:
        raise HTTPException(404, "Оплата или участник не найдены")
    if payment.booking_id is not None:
        raise HTTPException(409, "Оплата уже связана с тренировкой")
    if await db.scalar(select(SportGiftOrder.id).where(SportGiftOrder.payment_id == payment.id)) is not None:
        raise HTTPException(409, "Подарочный сертификат нельзя привязать как абонемент")
    if payment.membership_id is not None:
        raise HTTPException(409, "Оплата уже привязана")
    if payment.valid_until is not None:
        covering = _sport_participant_month_payments(
            organization.id, participant.id, payment.plan_id, payment.month, payment.month,
        )
        if await db.scalar(covering.limit(1)):
            raise HTTPException(409, "На выбранный месяц уже выставлена оплата")
    try:
        starts_on = date.fromisoformat(f"{payment.month}-01")
    except ValueError as exc:
        raise HTTPException(409, "У оплаты не указан месяц абонемента") from exc
    record = SportClientMembership(
        participant_id=participant.id, plan_id=payment.plan_id, plan_name=payment.plan_name,
        starts_on=starts_on, ends_on=payment.valid_until,
    )
    db.add(record)
    await db.flush()
    payment.membership_id = record.id
    payment.client_id = participant.user_id
    await db.commit()
    return {"payment": _sport_payment_card(payment, organization)}


@router.post("/organizations/{slug}/bookings/{booking_id}/payment")
async def create_individual_booking_payment(
    request: Request, slug: str, booking_id: int,
    paid_on: date | None = Form(None), method: str = Form("", max_length=80),
    db: AsyncSession = Depends(get_db),
):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    user, member, _ = await _gym_access(request, db, club.id)
    if not _can_sport(member, "issue_memberships") or (paid_on and not _can_sport(member, "confirm_payments")):
        raise HTTPException(403, "Нет прав для регистрации оплаты")
    zone = sport_club_timezone(club)
    today = datetime.now(zone).date()
    method = method.strip()
    if paid_on and (paid_on > today or not method):
        raise HTTPException(422, "Укажите способ и фактическую дату поступления")
    booking = await db.scalar(select(SportBooking).where(
        SportBooking.id == booking_id, SportBooking.organization_id == club.id, SportBooking.kind == "individual",
    ).with_for_update())
    if booking is None:
        raise HTTPException(404, "Индивидуальная запись не найдена")
    existing = await db.scalar(select(SportPayment).where(SportPayment.booking_id == booking.id))
    if existing is not None:
        if paid_on and existing.status != "paid":
            raise HTTPException(409, "Для занятия уже есть счёт. Подтвердите его в журнале оплат.")
        return {"payment": _sport_payment_card(existing, club)}
    if booking.price is None or booking.status == "cancelled":
        raise HTTPException(409, "Для этой записи нельзя выставить счёт")
    payment = SportPayment(
        organization_id=club.id, booking_id=booking.id, client_id=booking.client_id, created_by_id=user.id,
        member_name=(booking.child_name or booking.contact_name) if booking.participant == "child" else booking.contact_name,
        plan_name=(booking.selected_plan or {}).get("name") or booking.requested_discipline or "Индивидуальная тренировка",
        amount=booking.price, payment_date=today, month=(booking.requested_date or today).strftime("%Y-%m"),
        status="paid" if paid_on else "pending", paid_at=datetime.combine(paid_on, time.min, tzinfo=zone) if paid_on else None,
        method=method if paid_on else "",
    )
    db.add(payment)
    await db.commit()
    return {"payment": _sport_payment_card(payment, club)}


@router.post("/organizations/{slug}/payments/{payment_id}/status")
async def update_sport_payment_status(
    request: Request,
    slug: str,
    payment_id: int,
    status_value: str = Form(..., alias="status"),
    method: str = Form(""),
    paid_on: date | None = Form(None),
    expected_amount: Decimal | None = Form(None, ge=0),
    db: AsyncSession = Depends(get_db),
):
    if status_value not in {"paid", "pending"}:
        raise HTTPException(status_code=400, detail="Недопустимый статус оплаты")
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    actor, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "confirm_payments"):
        raise HTTPException(status_code=403, detail="Нет прав для подтверждения оплаты")
    payment = (await db.execute(
        select(SportPayment).where(
            SportPayment.id == payment_id,
            SportPayment.organization_id == organization.id,
        ).with_for_update()
    )).scalar_one_or_none()
    if payment is None:
        raise HTTPException(status_code=404, detail="Оплата не найдена")
    if status_value == "paid" and payment.status == "paid":
        return {"ok": True, "status": payment.status, "payment": _sport_payment_card(payment, organization)}
    first_part = (payment.period_parts or {}).get(payment.month, {})
    if (status_value == "paid" and (expected_amount is not None or first_part.get("manualAdjustment"))
            and expected_amount != Decimal(str(payment.amount))):
        raise HTTPException(409, "Сумма счёта изменилась. Откройте счёт заново")
    reserve_end = payment.due_date or payment.valid_until
    if (status_value == "paid" and first_part.get("promotion") and reserve_end
            and reserve_end < datetime.now(sport_club_timezone(organization)).date()):
        raise HTTPException(409, "Резерв скидки истёк. Обновите счёт")
    method = method.strip()
    if status_value == "paid" and not method:
        raise HTTPException(422, "Выберите фактический способ оплаты")
    if status_value == "paid" and len(method) > 80:
        raise HTTPException(status_code=400, detail="Название способа оплаты слишком длинное")
    local_tz = sport_club_timezone(organization)
    if paid_on and paid_on > datetime.now(local_tz).date():
        raise HTTPException(400, "Дата поступления ещё не наступила")
    if payment.booking_id and payment.status == "paid" and status_value == "pending":
        db.add(SportBookingEvent(organization_id=organization.id, booking_id=payment.booking_id, actor_id=actor.id,
               action="payment_unconfirmed", details={"paymentId": payment.id, "amount": str(payment.amount),
               "method": payment.method, "paidAt": payment.paid_at.isoformat() if payment.paid_at else None}))
    payment.status = status_value
    payment.review_requested_at = None
    payment.method = method if status_value == "paid" else ""
    if status_value != "paid":
        payment.paid_at = None
    elif paid_on is not None:
        payment.paid_at = datetime.combine(paid_on, time.min, tzinfo=local_tz)
    elif payment.paid_at is None:
        payment.paid_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True, "status": status_value, "payment": _sport_payment_card(payment, organization)}


@router.delete("/organizations/{slug}/payments/{payment_id}")
async def delete_sport_payment(request: Request, slug: str, payment_id: int, db: AsyncSession = Depends(get_db)):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "confirm_payments"):
        raise HTTPException(403, "Нет прав для удаления заявок на оплату")

    # Use the same lock order as checkout and invoice linking.
    await db.scalar(select(SportParticipant.id)
        .join(SportClientMembership, SportClientMembership.participant_id == SportParticipant.id)
        .join(SportPayment, SportPayment.membership_id == SportClientMembership.id)
        .where(SportPayment.organization_id == organization.id, SportPayment.id == payment_id)
        .with_for_update(of=SportParticipant))
    payment = await db.scalar(select(SportPayment).where(
        SportPayment.organization_id == organization.id, SportPayment.id == payment_id,
    ).with_for_update())
    if payment is None:
        raise HTTPException(404, "Заявка на оплату не найдена")
    if payment.status != "pending":
        raise HTTPException(409, "Подтверждённую оплату нельзя удалить")

    membership_id = payment.membership_id
    await db.delete(payment)
    if membership_id is not None:
        await db.flush()
        await db.execute(delete(SportClientMembership).where(SportClientMembership.id == membership_id))
    await db.commit()
    return {"ok": True}


@router.post("/organizations/{slug}/manage/profile")
async def update_sport_profile(
    request: Request,
    slug: str,
    data: SportProfileUpdate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для редактирования профиля")
    if data.partners is not None:
        if organization.slug != "sparta":
            raise HTTPException(422, "Раздел партнёров доступен только для Спарты")
        organization.partners = [partner.model_dump(mode="json") for partner in data.partners]
    if data.allow_time_requests is not None:
        organization.allow_time_requests = data.allow_time_requests
    if data.panel_settings is not None:
        old = organization.panel_settings or {}
        new = data.panel_settings.model_dump()
        if membership.role != "owner" and any(new[k] != old.get(k, default) for k, default in
                (("trials", "new"), ("payments", "review"), ("clients", "active"))):
            raise HTTPException(403, "Стартовые отборы меняет владелец")
        organization.panel_settings = new
    if data.track_attendance is not None:
        organization.track_attendance = data.track_attendance
    if data.name is not None:
        name = data.name.strip()
        if len(name) < 2:
            raise HTTPException(status_code=400, detail="Название слишком короткое")
        organization.name = name
    if data.description is not None:
        organization.description = data.description.strip()
    if data.address is not None:
        organization.address = data.address.strip()
    if "phone" in data.model_fields_set:
        norm = try_normalize_phone(data.phone) if data.phone and data.phone.strip() else None
        if data.phone and data.phone.strip() and norm is None:
            raise HTTPException(status_code=400, detail="Некорректный номер телефона")
        organization.phone = norm
    for field in ("email", "logo_url", "cover_url", "vk_url", "telegram_url"):
        if field in data.model_fields_set:
            value = getattr(data, field)
            setattr(organization, field, str(value) if value else None)
    await db.commit()
    await db.refresh(organization)
    return {"ok": True, "organization": _organization_response(organization)}


@router.post("/organizations/{slug}/manage/panel-menu")
async def update_sport_panel_menu(
    request: Request,
    slug: str,
    data: SportPanelMenuUpdate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not (_can_sport(membership, "edit_site") or _can_sport(membership, "manage_panel_preferences")):
        raise HTTPException(status_code=403, detail="Недостаточно прав для настройки меню панели")

    current = organization.panel_settings if isinstance(organization.panel_settings, dict) else {}
    updated = {**current, "order": data.order, "hidden": data.hidden}
    organization.panel_settings = updated
    await db.commit()
    return {"ok": True, "menu": {"order": data.order, "hidden": data.hidden}}


async def _sport_site_owner(request: Request, db: AsyncSession, slug: str) -> SportOrganization:
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(403, "Публичный сайт редактирует владелец клуба")
    return organization


async def _sport_site_editor(request: Request, db: AsyncSession, slug: str) -> SportOrganization:
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, member, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(member, "edit_site"):
        raise HTTPException(403, "Нет прав для редактирования сайта клуба")
    return organization


def _sport_payment_months(first: str, last: str):
    parts = func.jsonb_each(SportPayment.period_parts).table_valued(
        "key", "value", joins_implicitly=True,
    )
    in_period = parts.c.key.between(first, last)
    legacy_month = SportPayment.month.between(first, last)
    part_exists = select(1).select_from(parts).where(in_period).correlate(SportPayment).exists()
    part_total = select(func.sum(cast(
        cast(parts.c.value, SportPayment.period_parts.type)["amount"].astext, Numeric(14, 2),
    ))).select_from(parts).where(in_period).correlate(SportPayment).scalar_subquery()
    legacy = SportPayment.period_parts.is_(None)
    return (
        or_(legacy & legacy_month, part_exists),
        case((legacy & legacy_month, SportPayment.amount), else_=func.coalesce(part_total, 0)),
    )


def _sport_payment_period(start: date, end: date, local_tz: ZoneInfo):
    paid_in_period = (
        (SportPayment.status == "paid")
        & (SportPayment.paid_at >= datetime.combine(start, time.min, tzinfo=local_tz))
        & (SportPayment.paid_at < datetime.combine(end + timedelta(days=1), time.min, tzinfo=local_tz))
    )
    membership_month, membership_amount = _sport_payment_months(start.strftime("%Y-%m"), end.strftime("%Y-%m"))
    return paid_in_period, membership_month, membership_amount


@router.get("/organizations/{slug}/manage/payment-journal")
async def sport_payment_journal(
    request: Request, slug: str, month: date | None = None,
    status: Literal["all", "pending", "review", "paid", "outstanding", "received"] = "all",
    method: Literal["all", "cash", "qr", "card", "link", "transfer"] = "all",
    purchase: Literal["all", "monthly", "single", "gift", "individual"] = "all",
    gym: str = Query("", max_length=200),
    format: Literal["json", "xlsx", "print", "pdf"] = "json",
    search: str = Query("", max_length=100),
    sort: Literal["default", "name", "month", "amount", "status", "method", "purchase", "gym"] = "default",
    descending: bool = False, amount: Decimal | None = Query(None, ge=0),
    page: int = Query(1, ge=1), db: AsyncSession = Depends(get_db),
):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    _, membership, _ = await _gym_access(request, db, club.id)
    if not _can_sport(membership, "view_finances"):
        raise HTTPException(403, "Нет доступа к оплатам")
    zone = sport_club_timezone(club)
    first = (month or datetime.now(zone).date()).replace(day=1)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    if last == date.max:
        raise HTTPException(400, "Проверьте месяц")
    paid_in_period, membership_month, membership_amount = _sport_payment_period(first, last, zone)
    review = (SportPayment.status == "pending") & SportPayment.review_requested_at.is_not(None)
    wait = (SportPayment.status == "pending") & SportPayment.review_requested_at.is_(None)
    paid = SportPayment.status == "paid"
    in_club = SportPayment.organization_id == club.id
    received, paid_month, pending, reviews, month_count = (await db.execute(select(
        func.coalesce(func.sum(SportPayment.amount).filter(paid_in_period), 0),
        func.coalesce(func.sum(membership_amount).filter(paid, membership_month), 0),
        func.coalesce(func.sum(membership_amount).filter(SportPayment.status == "pending", membership_month), 0),
        func.count().filter(review), func.count().filter(membership_month),
    ).where(in_club))).one()
    condition = {
        "review": review,
        "received": paid_in_period,
        "outstanding": membership_month & (SportPayment.status == "pending"),
        "pending": membership_month & wait,
        "paid": membership_month & paid,
        "all": membership_month,
    }[status]
    is_gift = SportGiftOrder.id.is_not(None)
    is_individual = SportBooking.id.is_not(None)
    known_plan = SportMembershipPlan.id.is_not(None)
    is_monthly = or_(SportMembershipPlan.monthly.is_(True),
                     SportMembershipPlan.monthly.is_(None) & SportMembershipPlan.unit.ilike("%месяц%"))
    gym_address, coach_name = _sport_payment_assignment()
    legacy_unrestricted = SportClientMembership.training_id.is_(None)
    if slug == "sparta":
        legacy_unrestricted |= is_monthly
    unrestricted = func.coalesce(~SportMembershipPlan.checkout_settings["assignment"].as_boolean(), legacy_unrestricted)
    all_gyms = gym_address.is_(None) & ~is_gift & ~is_individual & known_plan & SportClientMembership.id.is_not(None) & unrestricted
    if gym:
        if gym == "all-club-venues":
            condition &= all_gyms
        elif gym == "without-venue":
            condition &= ~is_gift & ~all_gyms & gym_address.is_(None)
        else:
            condition &= ~is_gift & (all_gyms | (gym_address == gym))
    if purchase != "all":
        condition &= {"gift": is_gift, "individual": is_individual, "monthly": ~is_gift & ~is_individual & known_plan & is_monthly,
                       "single": ~is_gift & ~is_individual & known_plan & ~is_monthly}[purchase]
    if amount is not None:
        condition &= SportPayment.amount == amount
    if method != "all":
        normalized_method = func.translate(func.lower(SportPayment.method),
            "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ", "абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
        condition &= normalized_method.in_({"cash": ["наличные"], "qr": ["qr"],
            "card": ["карта", "карта в клубе"], "link": ["ссылка на оплату"],
            "transfer": ["перевод по реквизитам", "перевод"]}[method])
    if search.strip():
        term = search.strip()
        matches = [SportPayment.member_name.icontains(term, autoescape=True), SportParticipant.name.icontains(term, autoescape=True), User.full_name.icontains(term, autoescape=True),
                   SportParticipant.manual_contact_name.icontains(term, autoescape=True), SportGiftOrder.buyer_name.icontains(term, autoescape=True)]
        if digits := re.sub(r"\D", "", term):
            number = try_normalize_phone(term) or digits
            matches.extend((User.phone.contains(number, autoescape=True), SportGiftOrder.buyer_phone.contains(number, autoescape=True)))
        condition &= or_(*matches)
    statement = (select(SportPayment, SportClientMembership.starts_on, func.coalesce(SportParticipant.manual_contact_name, User.full_name),
                        User.phone, SportMembershipPlan, SportGiftOrder, SportParticipant.id, SportBooking.id, all_gyms, gym_address, coach_name, SportParticipant.name)
        .select_from(SportPayment)
        .outerjoin(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
        .outerjoin(User, User.id == SportPayment.client_id)
        .outerjoin(SportMembershipPlan, SportMembershipPlan.id == SportPayment.plan_id)
        .outerjoin(SportGiftOrder, SportGiftOrder.payment_id == SportPayment.id)
        .outerjoin(SportBooking, SportBooking.id == SportPayment.booking_id)
        .outerjoin(SportCoach, SportCoach.id == SportBooking.coach_id)
        .outerjoin(SportTraining, SportTraining.id == SportClientMembership.training_id)
        .outerjoin(SportParticipant, SportParticipant.id == func.coalesce(SportClientMembership.participant_id, SportBooking.participant_id))
        .where(in_club, condition))
    total = await db.scalar(select(func.count()).select_from(statement.with_only_columns(SportPayment.id).subquery()))
    ordering = {"review": SportPayment.review_requested_at.asc(), "received": SportPayment.paid_at.desc().nulls_last()}.get(status, SportPayment.id.desc())
    if sort != "default":
        column = {"name": SportPayment.member_name, "month": SportPayment.month, "amount": SportPayment.amount,
                  "status": case((paid, "paid"), (SportPayment.review_requested_at.is_not(None), "review"), else_="pending"),
                  "method": SportPayment.method, "gym": gym_address,
                  "purchase": case((is_gift, "gift"), (is_individual, "individual"), (is_monthly, "monthly"), else_="single")}[sort]
        ordering = (column.desc() if descending else column.asc()).nulls_last()
    ordered = statement.order_by(ordering, SportPayment.id.desc())
    rows = (await db.execute(ordered.limit(30).offset((page - 1) * 30) if format == "json" else ordered)).all()
    if format != "json":
        report = [("Спортсмен", "Контакт", "Покупка", "Сумма", "Выставлено", "Поступило", "Способ", "Статус", "Охват залов", "Тренер")]
        report.extend((item.member_name, phone or (gift.buyer_phone if gift else None) or contact, item.plan_name,
                       float(item.amount), item.payment_date, item.paid_at.astimezone(zone).date() if item.paid_at else None,
                       item.method, "Оплачено" if item.status == "paid" else "На проверке" if item.review_requested_at else "Ожидается",
                       "Все залы клуба" if clubwide else address or ("—" if gift else "Нет данных"), coach)
                      for item, _, contact, phone, _, gift, _, _, clubwide, address, coach, _ in rows)
        return _sport_table_export(format, "Журнал оплат", report)
    return {
        "payments": [{**_sport_payment_card(item, club), "startsOn": start, "representative": contact, "phone": phone,
                      "participantId": person_id, "bookingId": booking_id, "allGyms": bool(clubwide), "gym": address or None, "coach": coach,
                      "reportAssignment": item.report_assignment, "participantName": current_name,
                      "canAdjustAmount": bool(not gift and person_id and _can_adjust_sport_payment(membership, club)
                                              and _sport_payment_adjustment_part(item, plan)
                                              and (not item.valid_until or item.valid_until >= datetime.now(zone).date())),
                      "planType": "gift" if gift else "individual" if booking_id else ("monthly" if _sport_plan_monthly(plan) else "single") if plan else None,
                      **({"buyerName": gift.buyer_name, "buyerPhone": gift.buyer_phone,
                          "giverName": gift.giver_name, "anonymous": gift.anonymous} if gift else {})}
                     for item, start, contact, phone, plan, gift, person_id, booking_id, clubwide, address, coach, current_name in rows],
        "total": total,
        "summary": {"received": float(received), "paidForMonth": float(paid_month), "pending": float(pending),
                    "reviewCount": reviews, "monthCount": month_count},
    }


def _sport_payment_assignment():
    purchased = SportPayment.period_parts[SportPayment.month]["assignment"]
    return (
        func.coalesce(SportPayment.report_assignment["gym"].astext, purchased["gym"].astext,
                      SportTraining.gym, func.nullif(SportBooking.requested_gym, "")),
        func.coalesce(SportPayment.report_assignment["coach"].astext, purchased["coach"].astext,
                      func.nullif(SportTraining.coach, ""), SportCoach.name),
    )


class SportPaymentAdjustmentInput(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    expected_amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    reason: str = Field(min_length=1, max_length=200)
    due_date: date | None = None


@router.put("/organizations/{slug}/manage/payments/{payment_id:int}/amount")
async def adjust_sport_payment_amount(
    request: Request, slug: str, payment_id: int, data: SportPaymentAdjustmentInput,
    db: AsyncSession = Depends(get_db),
):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    actor, member, _ = await _gym_access(request, db, club.id)
    if not _can_adjust_sport_payment(member, club):
        raise HTTPException(403, "Изменять сумму может только администратор клуба с доступом к оплатам")
    row = (await db.execute(select(SportPayment, SportMembershipPlan)
        .join(SportMembershipPlan, (SportMembershipPlan.id == SportPayment.plan_id)
              & (SportMembershipPlan.organization_id == club.id))
        .join(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
        .join(SportParticipant, (SportParticipant.id == SportClientMembership.participant_id)
              & (SportParticipant.organization_id == club.id))
        .where(SportPayment.id == payment_id, SportPayment.organization_id == club.id,
               ~exists(select(SportGiftOrder.id).where(SportGiftOrder.payment_id == SportPayment.id)))
        .with_for_update(of=SportPayment))).one_or_none()
    if row is None:
        raise HTTPException(404, "Счёт за абонемент не найден")
    payment, plan = row
    part = _sport_payment_adjustment_part(payment, plan)
    if part is None:
        raise HTTPException(409, "Доступен только неоплаченный счёт за один месяц без акции и без отметки о переводе")
    today = datetime.now(sport_club_timezone(club)).date()
    if payment.valid_until and payment.valid_until < today:
        raise HTTPException(409, "Период абонемента уже завершился")
    current = Decimal(str(payment.amount))
    if current != data.expected_amount:
        raise HTTPException(409, "Сумма уже изменилась. Откройте счёт заново")
    reason = data.reason.strip()
    if not reason:
        raise HTTPException(422, "Укажите причину корректировки")
    due_date = data.due_date or payment.due_date
    if due_date and (due_date < today or (payment.valid_until and due_date > payment.valid_until)):
        raise HTTPException(422, "Укажите срок оплаты от сегодня до конца абонемента")
    if current == data.amount and due_date == payment.due_date:
        raise HTTPException(422, "Укажите новую сумму или новый срок оплаты")
    db.add(AdminAudit(actor_id=actor.id, action="sport_payment_amount_adjusted", target_type="sport_payment",
        target_id=payment.id, detail=json.dumps({
            "club_id": club.id, "month": payment.month, "old_amount": f"{current:.2f}", "new_amount": f"{data.amount:.2f}",
            "old_due_date": payment.due_date.isoformat() if payment.due_date else None,
            "new_due_date": due_date.isoformat() if due_date else None, "reason": reason,
        }, ensure_ascii=False)))
    payment.amount = data.amount
    payment.due_date = due_date
    payment.period_parts = {payment.month: {**part, "amount": f"{data.amount:.2f}",
        "dueDate": due_date.isoformat() if due_date else None, "manualAdjustment": True}}
    await db.commit()
    return {"payment": _sport_payment_card(payment, club)}


@router.put("/organizations/{slug}/manage/payments/{payment_id:int}/assignment")
async def update_sport_payment_assignment(
    request: Request, slug: str, payment_id: int,
    venue_id: int = Body(..., ge=1), coach_id: int = Body(..., ge=1),
    db: AsyncSession = Depends(get_db),
):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    _, member, _ = await _gym_access(request, db, club.id)
    if not (_can_sport(member, "view_finances") and _can_sport(member, "confirm_payments")):
        raise HTTPException(403, "Нет доступа к редактированию оплаты")
    payment = await db.scalar(select(SportPayment).where(
        SportPayment.id == payment_id, SportPayment.organization_id == club.id,
        SportPayment.booking_id.is_(None),
        ~exists(select(SportGiftOrder.id).where(SportGiftOrder.payment_id == SportPayment.id)),
    ).with_for_update())
    if payment is None:
        raise HTTPException(404, "Оплата абонемента не найдена")
    venue = await db.scalar(select(SportVenue).where(
        SportVenue.id == venue_id, SportVenue.organization_id == club.id, SportVenue.is_active,
    ))
    coach = await db.scalar(select(SportCoach).where(
        SportCoach.id == coach_id, SportCoach.organization_id == club.id, SportCoach.is_active,
    ))
    if venue is None or coach is None:
        raise HTTPException(422, "Выберите действующих тренера и зал этого клуба")
    payment.report_assignment = {"venueId": venue.id, "gym": venue.address, "coachId": coach.id, "coach": coach.name}
    await db.commit()
    return {"ok": True}


@router.get("/organizations/{slug}/manage/reports/payments")
async def report_sport_payments(
    request: Request, slug: str, start: date, end: date,
    gym: str = Query("", max_length=200),
    page: int = Query(1, ge=1), format: Literal["json", "csv", "xlsx"] = "json",
    scope: Literal["all", "membership_sales"] = "all",
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "view_finances"):
        raise HTTPException(403, "Нет доступа к отчётам об оплатах")
    if start > end or end == date.max:
        raise HTTPException(400, "Проверьте период отчёта")

    local_tz = sport_club_timezone(organization)
    today = datetime.now(local_tz).date()
    paid_in_period, membership_month, membership_amount = _sport_payment_period(start, end, local_tz)
    pending_in_period = (SportPayment.status == "pending") & membership_month
    overdue = pending_in_period & (SportPayment.due_date < today)
    paid_memberships = (SportPayment.status == "paid") & membership_month
    gym_address, coach_name = _sport_payment_assignment()
    base = (
        select(SportPayment, gym_address, coach_name)
        .outerjoin(SportClientMembership, SportClientMembership.id == SportPayment.membership_id)
        .outerjoin(SportTraining, SportTraining.id == SportClientMembership.training_id)
        .outerjoin(SportBooking, SportBooking.id == SportPayment.booking_id)
        .outerjoin(SportCoach, SportCoach.id == SportBooking.coach_id)
        .where(SportPayment.organization_id == organization.id)
    )
    if scope == "membership_sales":
        base = base.where(SportPayment.membership_id.is_not(None), SportPayment.status == "paid")
    metrics = {"received": paid_in_period, "pending": pending_in_period,
               "overdue": overdue, "paidForMonth": paid_memberships}
    breakdown_query = base.with_only_columns(gym_address.label("gym"), coach_name.label("coach"), *(
        func.coalesce(func.sum(SportPayment.amount if key == "received" else membership_amount)
                      .filter(condition), 0).label(key)
        for key, condition in metrics.items()
    )).where(or_(paid_in_period, pending_in_period, paid_memberships))
    if gym:
        breakdown_query = breakdown_query.where(or_(gym_address == gym, gym_address.is_(None)))
    breakdown = [{"gym": row.gym, "coach": row.coach, **{key: float(row[key]) for key in metrics}}
                 for row in (await db.execute(breakdown_query.group_by(gym_address, coach_name)
                                              .order_by(gym_address, coach_name))).mappings()]
    statement = base.where(paid_in_period if format != "json" or scope == "membership_sales" else or_(paid_in_period, pending_in_period))
    if gym:
        statement = statement.where(or_(gym_address == gym, gym_address.is_(None)))
    total = await db.scalar(select(func.count()).select_from(statement.subquery()))
    statement = statement.order_by(SportPayment.paid_at.desc().nulls_last(), SportPayment.id.desc())
    if format == "json":
        statement = statement.limit(30).offset((page - 1) * 30)
    if scope == "membership_sales" or format == "xlsx":
        statement = statement.outerjoin(User, User.id == SportPayment.client_id).add_columns(User.full_name)
        payments = [{
            **_sport_payment_card(item, organization), "gym": venue, "coach": coach, "buyerName": buyer,
            "paidOn": item.paid_at.astimezone(local_tz).strftime("%Y-%m-%d %H:%M") if item.paid_at else "",
        } for item, venue, coach, buyer in (await db.execute(statement)).all()]
    else:
        payments = [{**_sport_payment_card(item, organization), "gym": venue, "coach": coach}
                    for item, venue, coach in (await db.execute(statement)).all()]

    if format == "xlsx":
        rows = [["Номер оплаты", "Покупатель", "На чьё имя", "Тариф", "Сумма, ₽", "Дата счёта",
                 "Дата и время оплаты", "Месяцы", "Действует до", "Способ", "Зал", "Тренер"]]
        rows.extend([
            int(item["id"]), item["buyerName"], item["name"], item["plan"], item["amount"], item["date"],
            item["paidOn"] or item["paidAt"],
            ", ".join(part["month"] for part in item["parts"]) or item["month"],
            item["validUntil"], item["method"], item["gym"], item["coach"],
        ] for item in payments)
        return Response(payment_workbook(rows),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="sport-membership-sales.xlsx"'})

    if format == "csv":
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(["Участник", "Тариф", "Сумма", "Месяц", "Статус", "Оплачено", "Оплатить до", "Действует до", "Способ", "Зал", "Тренер"])
        for item in payments:
            values = [item[key] for key in ("name", "plan", "amount", "month", "status", "paidAt", "dueDate", "validUntil", "method")]
            values.append(item["gym"] or "Зал не привязан")
            values.append(item["coach"] or "Тренер не указан")
            writer.writerow([
                "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
                for value in values
            ])
        return Response("﻿" + stream.getvalue(), media_type="text/csv", headers={
            "Content-Disposition": 'attachment; filename="sport-payments.csv"',
        })

    assigned = {key: round(sum(row[key] for row in breakdown if row["gym"] is not None), 2) for key in metrics}
    unassigned = {key: round(sum(row[key] for row in breakdown if row["gym"] is None), 2) for key in metrics}
    period_length = (end - start).days + 1
    comparison = None
    if scope != "membership_sales" and start.toordinal() > period_length:
        previous_start = start - timedelta(days=period_length)
        previous_end = start - timedelta(days=1)
        previous_paid, _, _ = _sport_payment_period(previous_start, previous_end, local_tz)
        previous_query = base.with_only_columns(func.coalesce(func.sum(SportPayment.amount), 0)).where(previous_paid)
        if gym:
            previous_query = previous_query.where(gym_address == gym)
        comparison = {
            "start": previous_start, "end": previous_end,
            "received": float(await db.scalar(previous_query)),
        }
    return {
        "gym": gym, "assigned": assigned, "unassigned": unassigned,
        "summary": assigned if gym else {key: round(assigned[key] + unassigned[key], 2) for key in metrics},
        "total": total, "payments": payments, "comparison": comparison, "breakdown": breakdown,
    }


@router.get("/organizations/{slug}/manage/reports/attendance")
async def report_sport_attendance(
    request: Request, slug: str, start: date, end: date,
    gym: str = Query("", max_length=200), discipline: str = Query("", max_length=120),
    coach_id: int | None = None, page: int = Query(1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    if start > end:
        raise HTTPException(400, "Проверьте период отчёта")
    statement = (
        select(SportBooking, SportTraining, SportCoach.name)
        .outerjoin(SportTraining, SportTraining.id == SportBooking.training_id)
        .outerjoin(SportCoach, SportCoach.id == func.coalesce(SportBooking.attendance_coach_id, SportTraining.coach_id, SportBooking.coach_id))
        .where(SportBooking.organization_id == organization.id, SportBooking.requested_date.between(start, end))
    )
    if gym:
        statement = statement.where(SportBooking.requested_gym == gym)
    if discipline:
        statement = statement.where(SportBooking.requested_discipline == discipline)
    if coach_id is not None:
        statement = statement.where(SportCoach.id == coach_id)
    scoped = statement.subquery()
    counts = dict((await db.execute(select(scoped.c.status, func.count()).group_by(scoped.c.status))).all())
    rows = (await db.execute(statement.order_by(SportBooking.requested_date.desc(), SportBooking.id.desc())
        .limit(30).offset((page - 1) * 30))).all()
    total = sum(counts.values())
    summary = {key: counts.get(key, 0) for key in ("came", "no_show", "cancelled")}
    summary["unmarked"] = total - sum(summary.values())
    return {"total": total, "summary": summary, "visits": [{
        "id": booking.id, "name": booking.child_name or booking.contact_name,
        "date": booking.requested_date, "time": _sport_booking_time(booking, training),
        "gym": booking.requested_gym, "discipline": booking.requested_discipline,
        "coach": coach_name or (training.coach if training else ""),
        "status": booking.status, "cancelledBy": booking.cancelled_by, "cancellationReason": booking.cancellation_reason,
    } for booking, training, coach_name in rows]}


def _sport_trial_followups(organization: SportOrganization, start: date, end: date, gym: str = ""):
    membership = SportClientMembership
    paid_date = cast(func.timezone(sport_club_timezone(organization).key, SportPayment.paid_at), Date)
    paid_after_visit = exists(select(SportPayment.id).join(membership, membership.id == SportPayment.membership_id).where(
        SportPayment.organization_id == organization.id,
        membership.participant_id == SportBooking.participant_id,
        membership.ends_on.is_not(None), SportPayment.status == "paid", paid_date >= SportBooking.requested_date,
    ))
    statement = select(
        SportParticipant.id.label("id"), SportParticipant.name.label("name"),
        func.max(SportBooking.requested_date).label("visited_on"),
    ).join(SportBooking, SportBooking.participant_id == SportParticipant.id).where(
        SportParticipant.organization_id == organization.id,
        SportBooking.organization_id == organization.id, SportBooking.kind == "Пробное",
        SportBooking.status == "came", SportBooking.requested_date.between(start, end), ~paid_after_visit,
    ).group_by(SportParticipant.id, SportParticipant.name)
    return statement.where(SportBooking.requested_gym == gym) if gym else statement


@router.get("/organizations/{slug}/manage/reports/trial-followups")
async def report_sport_trial_followups(
    request: Request, slug: str, start: date, end: date, gym: str = Query("", max_length=200),
    page: int = Query(1, ge=1), db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    _, member, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(member, "view_finances"):
        raise HTTPException(403, "Нет доступа к данным об оплатах")
    if start > end:
        raise HTTPException(400, "Проверьте период отчёта")
    prospects = _sport_trial_followups(organization, start, end, gym).subquery()
    total = await db.scalar(select(func.count()).select_from(prospects))
    rows = (await db.execute(select(
        prospects, SportParticipant.followup["next_on"].astext.label("next_on"),
        SportParticipant.followup["responsible"].astext.label("responsible"),
    ).join(SportParticipant, SportParticipant.id == prospects.c.id).order_by(
        prospects.c.visited_on.desc(), prospects.c.id,
    ).limit(30).offset((page - 1) * 30))).mappings()
    return {"total": total, "followups": [dict(row) for row in rows]}


@router.get("/organizations/{slug}/manage/reports/trials")
async def report_sport_trials(
    request: Request, slug: str, start: date, end: date, gym: str = Query("", max_length=200),
    db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    _, member, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(member, "view_finances"):
        raise HTTPException(403, "Нет доступа к данным об оплатах")
    if start > end or end == date.max:
        raise HTTPException(400, "Проверьте период отчёта")

    conversion_days = 30
    local_tz = sport_club_timezone(organization)
    zone = local_tz.key
    paid_date = cast(func.timezone(zone, SportPayment.paid_at), Date)
    purchased = exists(select(SportPayment.id).join(
        SportClientMembership, SportClientMembership.id == SportPayment.membership_id,
    ).where(
        SportPayment.organization_id == organization.id,
        SportPayment.status == "paid",
        SportClientMembership.participant_id == SportBooking.participant_id,
        SportClientMembership.ends_on.is_not(None),
        paid_date >= SportBooking.requested_date,
        paid_date <= SportBooking.requested_date + conversion_days,
    ))
    arrived = SportBooking.status == "came"
    participant_count = func.count(func.distinct(SportBooking.participant_id))
    statement = select(
        participant_count, participant_count.filter(arrived), participant_count.filter(arrived, purchased),
        func.max(SportBooking.requested_date).filter(arrived),
    ).where(
        SportBooking.organization_id == organization.id, SportBooking.kind == "Пробное",
        SportBooking.created_at >= datetime.combine(start, time.min, tzinfo=local_tz),
        SportBooking.created_at < datetime.combine(end + timedelta(days=1), time.min, tzinfo=local_tz),
    )
    if gym:
        statement = statement.where(SportBooking.requested_gym == gym)
    signed, visited, converted, latest_visit = (await db.execute(statement)).one()
    today = datetime.now(local_tz).date()
    return {"signed": signed, "visited": visited, "converted": converted, "start": start, "end": end,
            "conversionDays": conversion_days,
            "provisional": latest_visit is not None and (today - latest_visit).days < conversion_days}


@router.get("/organizations/{slug}/manage/reports/memberships")
async def report_sport_memberships(
    request: Request, slug: str, start: date, end: date, gym: str = Query("", max_length=200),
    status: Literal["active", "pending", "unregistered", "soon", "expired", "renewed"] = "active",
    page: int = Query(1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, member, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(member, "view_finances"):
        raise HTTPException(403, "Нет доступа к отчётам об абонементах")
    if start > end or end > date.max - timedelta(days=7):
        raise HTTPException(400, "Проверьте период отчёта")

    m = SportClientMembership
    prior = aliased(SportClientMembership)
    conditions = {
        "active": _sport_membership_is_active(end),
        "pending": _sport_membership_covers(end) & (SportPayment.status == "pending"),
        "unregistered": _sport_membership_covers(end) & SportPayment.id.is_(None),
        "soon": _sport_membership_expires_soon(end),
        "expired": (m.ends_on < end) & (m.ends_on >= start),
        "renewed": m.starts_on.between(start, end) & exists(select(prior.id).where(
            prior.participant_id == m.participant_id, prior.id != m.id,
            prior.ends_on < m.starts_on, prior.ends_on >= m.starts_on - 30,
        )),
    }
    scope = [
        SportParticipant.organization_id == organization.id,
        *((SportTraining.gym == gym,) if gym else ()),
    ]
    joined = (
        select(m.id)
        .select_from(m)
        .join(SportParticipant, SportParticipant.id == m.participant_id)
        .outerjoin(SportTraining, SportTraining.id == m.training_id)
        .where(*scope)
    )
    with_payment = joined.outerjoin(SportPayment, SportPayment.membership_id == m.id)
    counts = (await db.execute(with_payment.with_only_columns(
        *(func.count().filter(condition).label(key) for key, condition in conditions.items()),
    ))).mappings().one()
    parts = func.jsonb_each(func.coalesce(
        SportPayment.period_parts,
        func.jsonb_build_object(SportPayment.month, func.jsonb_build_object("amount", SportPayment.amount)),
    )).table_valued("key", "value").lateral()
    first_month, last_month = start.strftime("%Y-%m"), end.strftime("%Y-%m")
    paid_by_month = (await db.execute(
        joined.join(SportPayment, SportPayment.membership_id == m.id)
        .join(parts, true())
        .with_only_columns(parts.c.key, func.sum(cast(
            cast(parts.c.value, SportPayment.period_parts.type)["amount"].astext, Numeric(14, 2),
        )))
        .where(SportPayment.status == "paid", parts.c.key.between(first_month, last_month))
        .group_by(parts.c.key).order_by(parts.c.key)
    )).all()
    rows = (await db.execute(
        with_payment.with_only_columns(m, SportParticipant.name, SportPayment.status, SportTraining.gym)
        .where(conditions[status]).order_by(m.starts_on.desc(), m.id.desc()).limit(30).offset((page - 1) * 30)
    )).all()
    return {"asOf": end, "total": counts[status], "summary": dict(counts),
            "paidByMonth": [{"month": month, "amount": float(amount)} for month, amount in paid_by_month],
            "memberships": [{
        "id": item.id, "participantId": item.participant_id, "name": name, "plan": item.plan_name,
        "startsOn": item.starts_on, "endsOn": item.ends_on, "paymentStatus": payment_status, "gym": gym_name,
    } for item, name, payment_status, gym_name in rows]}


@router.get("/organizations/{slug}/manage/payment-settings")
async def get_sport_payment_settings(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Клуб не найден")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "view_finances"):
        raise HTTPException(403, "Нет доступа к настройкам оплаты")
    return _sport_payment_settings(organization)


@router.put("/organizations/{slug}/manage/payment-settings")
async def update_sport_payment_settings(
    request: Request, slug: str, data: SportPaymentSettings, db: AsyncSession = Depends(get_db),
):
    organization = await _sport_site_owner(request, db, slug)
    config = _sport_submitted_proration(slug, data.model_dump(mode="json"))
    if "timezone" not in data.model_fields_set:
        config["timezone"] = sport_club_timezone(organization).key
    organization.payment_settings = config
    await db.commit()
    return _sport_payment_settings(organization)


def _sport_submitted_proration(slug: str, config: dict) -> dict:
    if slug == "sparta" and not config.get("custom_proration"):
        if config["proration_method"] == "weekly" and config["proration_start_day"] != 11:
            raise HTTPException(422, "Для «Спарты» недельные доли должны начинаться с 11-го числа")
        config.update(include_next_month=True, proration_start_day=11,
                      proration_method=config["proration_method"] or "daily")
    return config


@router.post("/organizations/{slug}/manage/payment-settings/preview")
async def preview_sport_payment_settings(
    request: Request, slug: str, data: SportProrationPreview, db: AsyncSession = Depends(get_db),
):
    await _sport_site_owner(request, db, slug)
    month = data.month.replace(day=1)
    if month.year == date.max.year and month.month == date.max.month:
        raise HTTPException(422, "Выберите более ранний месяц")
    config = _sport_submitted_proration(slug, data.model_dump(mode="json", exclude={"month", "price", "billing_period"}))
    include_next = None if data.billing_period is None else data.billing_period == "current_and_next"
    rows = []
    for day in range(1, monthrange(month.year, month.month)[1] + 1):
        purchase_day = month.replace(day=day)
        parts = membership_checkout_parts(data.price, purchase_day, config, include_next=include_next)
        total = sum(Decimal(part["amount"]) for part in parts.values())
        rows.append({"date": purchase_day, "amount": format(total, ".2f"), "parts": _sport_checkout_parts_payload(parts)})
    return {"rows": rows}


def _sport_document_data(organization: SportOrganization) -> dict:
    return {
        "documents": organization.site_documents or [],
        "agreements": training_agreements(organization.training_agreements, use_sparta_defaults=organization.slug == "sparta"),
    }


async def _sport_document_owner(request: Request, db: AsyncSession, slug: str, *, lock: bool = False) -> SportOrganization:
    organization = await _sport_site_owner(request, db, slug)
    if lock:
        organization = (await db.execute(
            select(SportOrganization).where(SportOrganization.id == organization.id)
            .with_for_update().execution_options(populate_existing=True)
        )).scalar_one()
    return organization


@router.get("/organizations/{slug}/manage/documents")
async def get_sparta_documents(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    return _sport_document_data(await _sport_document_owner(request, db, slug))


@router.put("/organizations/{slug}/manage/agreements/{audience}")
async def save_sparta_agreement(
    request: Request, slug: str, audience: Literal["adult", "minor"],
    title: str = Form(..., min_length=1, max_length=200),
    text: str = Form(..., min_length=1, max_length=20000),
    db: AsyncSession = Depends(get_db),
):
    org = await _sport_document_owner(request, db, slug, lock=True)
    if not title.strip() or not text.strip():
        raise HTTPException(400, "Введите название и текст согласия")
    org.training_agreements = {**(org.training_agreements or {}), audience: {"title": title.strip(), "text": text.strip()}}
    await db.commit()
    return _sport_document_data(org)


async def _save_sport_document(org, db, document_id, title, file, published):
    rows = list(org.site_documents or [])
    previous = next((row for row in rows if row["id"] == document_id), None) if document_id else None
    if document_id and previous is None:
        raise HTTPException(404, "Документ не найден")
    if not title.strip() or (previous is None and file is None):
        raise HTTPException(400, "Укажите название и добавьте файл")
    if previous is None and len(rows) >= 50:
        raise HTTPException(400, "В списке уже 50 документов")
    uploaded = None
    if file is not None:
        try:
            uploaded = await save_sport_document(file)
        except UploadError as exc:
            raise HTTPException(400, str(exc)) from exc
    row = {"id": document_id or secrets.token_hex(12), "title": title.strip(),
           "url": uploaded or previous["url"],
           "published": published if published is not None else (previous or {}).get("published", True)}
    if previous:
        rows[rows.index(previous)] = row
    else:
        rows.append(row)
    org.site_documents = rows
    try:
        await db.commit()
    except Exception:
        if uploaded:
            delete_stored(uploaded)
        raise
    if uploaded and previous:
        delete_stored(previous["url"])
    return _sport_document_data(org)


@router.post("/organizations/{slug}/manage/documents")
async def create_sparta_document(
    request: Request, slug: str, title: str = Form(..., max_length=200),
    file: UploadFile = File(...), published: bool | None = Form(None), db: AsyncSession = Depends(get_db),
):
    org = await _sport_document_owner(request, db, slug, lock=True)
    return await _save_sport_document(org, db, None, title, file, published)


@router.put("/organizations/{slug}/manage/documents/{document_id}")
async def update_sparta_document(
    request: Request, slug: str, document_id: str, title: str = Form(..., max_length=200),
    file: UploadFile | None = File(None), published: bool | None = Form(None), db: AsyncSession = Depends(get_db),
):
    org = await _sport_document_owner(request, db, slug, lock=True)
    return await _save_sport_document(org, db, document_id, title, file, published)


@router.delete("/organizations/{slug}/manage/documents/{document_id}")
async def delete_sparta_document(request: Request, slug: str, document_id: str, db: AsyncSession = Depends(get_db)):
    org = await _sport_document_owner(request, db, slug, lock=True)
    rows = org.site_documents or []
    previous = next((row for row in rows if row["id"] == document_id), None)
    if previous is None:
        raise HTTPException(404, "Документ не найден")
    org.site_documents = [row for row in rows if row["id"] != document_id]
    await db.commit()
    delete_stored(previous["url"])
    return _sport_document_data(org)


@router.post("/organizations/{slug}/manage/site-photo")
async def upload_sport_site_photo(request: Request, slug: str, photo: UploadFile = File(...), section: str = Form(""), db: AsyncSession = Depends(get_db)):
    organization = await _sport_site_editor(request, db, slug)
    if section == "gallery":
        count = await db.scalar(select(func.count(SportGalleryImage.id)).where(
            SportGalleryImage.organization_id == organization.id,
            SportGalleryImage.is_active.is_(True),
        ))
        if count >= 16:
            raise HTTPException(400, "В галерее может быть не более 16 фотографий")
    try:
        return {"url": await save_image(photo, "sport-site")}
    except UploadError as exc:
        raise HTTPException(400, str(exc)) from exc


async def _sport_site_item(request, db, slug, model, item_id):
    organization = await _sport_site_editor(request, db, slug)
    item = await db.scalar(select(model).where(
        model.id == item_id, model.organization_id == organization.id,
        *((model.is_active.is_(True),) if model is not SportMembershipPlan else ()),
    ).with_for_update())
    if item is None:
        raise HTTPException(404, "Запись не найдена")
    return item


async def _save_sport_site_item(db, item, data, *, omit=None):
    for key, value in data.model_dump(exclude=omit).items():
        setattr(item, key, value.strip() if isinstance(value, str) else value)
    await db.commit()
    return {"ok": True, "id": item.id}


@router.put("/organizations/{slug}/manage/venues/{item_id}")
async def update_sport_venue(request: Request, slug: str, item_id: int, data: SportVenueCreate, db: AsyncSession = Depends(get_db)):
    item = await _sport_site_item(request, db, slug, SportVenue, item_id)
    address = data.address.strip()
    photos = _sport_venue_photos(item, slug)
    if "photo_url" in data.model_fields_set:
        cover = data.photo_url
        if cover != (photos[0] if photos else None):
            tail = [url for url in photos[1:] if url != cover]
            photos = [cover, *tail] if cover else tail
            item.photo_urls = photos
            item.photo_url = photos[0] if photos else None
    if address != item.address:
        await db.execute(update(SportTraining).where(
            SportTraining.organization_id == item.organization_id,
            or_(SportTraining.venue_id == item.id, SportTraining.venue_id.is_(None) & (SportTraining.gym == item.address)),
        ).values(gym=address))
        item.photo_urls = photos
        item.photo_url = photos[0] if photos else None
    return await _save_sport_site_item(db, item, data, omit={"photo_url"})


def _check_sport_venue_photo_version(venue: SportVenue, slug: str, expected: list[str]) -> list[str]:
    photos = _sport_venue_photos(venue, slug)
    if photos != expected:
        raise HTTPException(409, "Фотографии уже изменились. Обновите список и повторите действие.")
    return photos


async def _save_sport_venue_photos(db: AsyncSession, venue: SportVenue, photos: list[str]):
    venue.photo_urls = photos
    venue.photo_url = photos[0] if photos else None
    await db.commit()
    return {"photos": photos}


@router.put("/organizations/{slug}/manage/venues/{item_id}/photos")
async def update_sport_venue_photos(request: Request, slug: str, item_id: int, data: SportVenuePhotosUpdate,
                                    db: AsyncSession = Depends(get_db)):
    venue = await _sport_site_item(request, db, slug, SportVenue, item_id)
    _check_sport_venue_photo_version(venue, slug, data.expected)
    return await _save_sport_venue_photos(db, venue, data.photos)


@router.post("/organizations/{slug}/manage/venues/{item_id}/photos")
async def upload_sport_venue_photo(request: Request, slug: str, item_id: int, photo: UploadFile = File(...),
                                   expected: list[str] = Form(default_factory=list),
                                   replace_index: int | None = Form(None, ge=0, le=9),
                                   db: AsyncSession = Depends(get_db)):
    venue = await _sport_site_item(request, db, slug, SportVenue, item_id)
    photos = _check_sport_venue_photo_version(venue, slug, expected)
    if replace_index is None and len(photos) >= 10:
        raise HTTPException(400, "В галерее зала может быть не более 10 фотографий")
    if replace_index is not None and replace_index >= len(photos):
        raise HTTPException(404, "Фотография не найдена")
    try:
        url = await save_image(photo, "sport-site")
    except UploadError as exc:
        raise HTTPException(400, str(exc)) from exc
    if replace_index is None:
        photos.append(url)
    else:
        photos[replace_index] = url
    return await _save_sport_venue_photos(db, venue, photos)


@router.put("/organizations/{slug}/manage/disciplines/{item_id}")
async def update_sport_discipline(request: Request, slug: str, item_id: int, data: SportDisciplineCreate, db: AsyncSession = Depends(get_db)):
    item = await _sport_site_item(request, db, slug, SportDiscipline, item_id)
    return await _save_sport_site_item(db, item, data)


async def _validate_sport_plan_services(db: AsyncSession, club_id: int, data: SportPlanCreate, code: str):
    if data.checkout_settings:
        rules = data.checkout_settings
        for model, ids in ((SportCoach, rules.coaches), (SportVenue, rules.venues)):
            valid = await db.scalar(select(func.count()).select_from(model).where(model.organization_id == club_id,
                                    model.id.in_(ids), model.is_active)) if ids else 0
            if valid != len(ids):
                raise HTTPException(422, "Проверьте доступных тренеров и залы")
        if rules.duration_days and data.monthly:
            raise HTTPException(422, "Выберите один способ расчёта срока абонемента")
    if not data.service_ids:
        return
    if (data.booking_kind or code) != "individual":
        raise HTTPException(400, "Услуги можно выбрать только для индивидуального тарифа")
    ids = set(data.service_ids)
    valid = await db.scalar(select(func.count()).select_from(SportService).where(
        SportService.organization_id == club_id, SportService.is_active.is_(True), SportService.id.in_(ids),
    ))
    if valid != len(ids) or len(ids) != len(data.service_ids):
        raise HTTPException(400, "Выберите действующие услуги этого клуба без повторов")


@router.get("/organizations/{slug}/manage/services")
async def list_sport_plan_services(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    club = await _sport_site_editor(request, db, slug)
    rows = (await db.execute(select(SportService.id, SportService.name, SportCoach.name)
        .outerjoin(SportCoach, SportCoach.id == SportService.coach_id)
        .where(SportService.organization_id == club.id, SportService.is_active.is_(True))
        .order_by(SportService.name, SportService.id))).all()
    return [{"id": row[0], "name": row[1], "coach": row[2]} for row in rows]


@router.put("/organizations/{slug}/manage/plans/{item_id}")
async def update_sport_plan(request: Request, slug: str, item_id: int, data: SportPlanCreate, db: AsyncSession = Depends(get_db)):
    item = await _sport_site_item(request, db, slug, SportMembershipPlan, item_id)
    await _validate_sport_plan_services(db, item.organization_id, data, item.code)
    omit = {"code"} | ({"service_ids", "checkout_settings", "is_active"} - data.model_fields_set)
    return await _save_sport_site_item(db, item, data, omit=omit)


@router.put("/organizations/{slug}/manage/gallery/{item_id}")
async def update_sport_gallery_image(request: Request, slug: str, item_id: int, data: SportGalleryCreate, db: AsyncSession = Depends(get_db)):
    item = await _sport_site_item(request, db, slug, SportGalleryImage, item_id)
    return await _save_sport_site_item(db, item, data)


@router.post("/organizations/{slug}/manage/venues")
async def create_sport_venue(
    request: Request,
    slug: str,
    data: SportVenueCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления залов")
    venue = SportVenue(
        organization_id=organization.id,
        name=data.name.strip(),
        address=data.address.strip(),
        description=data.description.strip(),
        hours=data.hours.strip(),
        photo_url=data.photo_url.strip() if data.photo_url else None,
    )
    db.add(venue)
    await db.commit()
    await db.refresh(venue)
    return {"ok": True, "id": venue.id, "name": venue.name, "address": venue.address}


@router.delete("/organizations/{slug}/manage/venues/{venue_id}")
async def delete_sport_venue(
    request: Request,
    slug: str,
    venue_id: int,
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления залов")
    venue = (await db.execute(
        select(SportVenue).where(
            SportVenue.id == venue_id,
            SportVenue.organization_id == organization.id,
        )
    )).scalar_one_or_none()
    if venue is None:
        raise HTTPException(status_code=404, detail="Зал не найден")
    venue.is_active = False
    await db.execute(update(SportTraining).where(
        SportTraining.organization_id == organization.id, SportTraining.gym == venue.address,
    ).values(is_active=False))
    await db.commit()
    return {"ok": True}


@router.post("/organizations/{slug}/manage/disciplines")
async def create_sport_discipline(
    request: Request,
    slug: str,
    data: SportDisciplineCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления направлений")
    discipline = SportDiscipline(
        organization_id=organization.id,
        name=data.name.strip(),
        description=data.description.strip(),
        level=data.level.strip(),
        photo_url=data.photo_url,
    )
    db.add(discipline)
    await db.commit()
    await db.refresh(discipline)
    return {"ok": True, "id": discipline.id, "name": discipline.name}


@router.delete("/organizations/{slug}/manage/disciplines/{discipline_id}")
async def delete_sport_discipline(
    request: Request,
    slug: str,
    discipline_id: int,
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления направлений")
    discipline = (await db.execute(
        select(SportDiscipline).where(
            SportDiscipline.id == discipline_id,
            SportDiscipline.organization_id == organization.id,
        )
    )).scalar_one_or_none()
    if discipline is None:
        raise HTTPException(status_code=404, detail="Направление не найдено")
    discipline.is_active = False
    await db.commit()
    return {"ok": True}


@router.post("/organizations/{slug}/manage/plans")
async def create_sport_plan(
    request: Request,
    slug: str,
    data: SportPlanCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления тарифов")
    await _validate_sport_plan_services(db, organization.id, data, data.code)
    plan = SportMembershipPlan(
        organization_id=organization.id,
        code=data.code.strip(),
        name=data.name.strip(),
        price=data.price,
        unit=data.unit.strip(),
        items=data.items,
        featured=data.featured,
        booking_kind=data.booking_kind,
        monthly=data.monthly,
        service_ids=data.service_ids, is_active=data.is_active,
        checkout_settings=data.checkout_settings.model_dump() if data.checkout_settings else None,
    )
    db.add(plan)
    await db.commit()
    await db.refresh(plan)
    return {"ok": True, "id": plan.id, "name": plan.name, "price": plan.price}


@router.delete("/organizations/{slug}/manage/plans/{plan_id}")
async def delete_sport_plan(
    request: Request,
    slug: str,
    plan_id: int,
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления тарифов")
    plan = (await db.execute(
        select(SportMembershipPlan).where(
            SportMembershipPlan.id == plan_id,
            SportMembershipPlan.organization_id == organization.id,
        )
    )).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="Тариф не найден")
    plan.is_active = False
    await db.commit()
    return {"ok": True}


@router.post("/organizations/{slug}/manage/gallery")
async def create_sport_gallery_image(
    request: Request,
    slug: str,
    data: SportGalleryCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления фото")
    photo_count = await db.scalar(select(func.count(SportGalleryImage.id)).where(
        SportGalleryImage.organization_id == organization.id,
        SportGalleryImage.is_active.is_(True),
    ))
    if photo_count >= 16:
        raise HTTPException(status_code=400, detail="В галерее может быть не более 16 фотографий")
    image = SportGalleryImage(
        organization_id=organization.id,
        image_url=data.image_url.strip(),
        alt_text=data.alt_text.strip(),
        caption=data.caption.strip(),
        sort_order=data.sort_order,
    )
    db.add(image)
    await db.commit()
    await db.refresh(image)
    return {"ok": True, "id": image.id, "image_url": image.image_url}


@router.get("/coaches/{coach_id}/services")
async def get_coach_services(
    coach_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Список услуг тренера."""
    coach = await _accessible_coach(db, coach_id)
    if coach is None:
        raise HTTPException(status_code=404, detail="Тренер не найден")
    services = (
        await db.execute(
            select(SportService).where(
                or_(SportService.coach_id == coach_id, SportService.coach_id.is_(None)),
                SportService.organization_id == coach.organization_id,
                SportService.is_active.is_(True),
            )
        )
    ).scalars().all()
    return [
        {
            "id": s.id,
            "name": s.name,
            "description": s.description,
            "price": s.price,
            "duration_minutes": s.duration_minutes,
            "dated_window": s.description == "dated-window",
        }
        for s in services
    ]


@router.get("/organizations/{slug}/coaches/{coach_id}/schedule")
async def get_sport_coach_setup(request: Request, slug: str, coach_id: int, db: AsyncSession = Depends(get_db)):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, member, coach = await _gym_access(request, db, organization.id)
    if not (_can_sport(member, "manage_schedule") or _can_sport(member, "manage_coaches") or (coach and coach.id == coach_id)):
        raise HTTPException(403, "Нет доступа к настройкам тренера")
    if not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == coach_id, SportCoach.organization_id == organization.id, SportCoach.is_active.is_(True),
    )):
        raise HTTPException(404, "Тренер не найден")
    schedule = (await db.scalars(select(SportCoachSchedule).where(
        SportCoachSchedule.coach_id == coach_id, SportCoachSchedule.is_active.is_(True),
        SportCoachSchedule.window_date.is_(None),
    ).order_by(SportCoachSchedule.day_of_week, SportCoachSchedule.start_time))).all()
    services = (await db.scalars(select(SportService).where(
        SportService.organization_id == organization.id, SportService.is_active.is_(True),
        or_(SportService.coach_id.is_(None), SportService.coach_id == coach_id),
    ).order_by(SportService.id))).all()
    return {
        "schedules": [{
            "day_of_week": item.day_of_week, "start_time": item.start_time.strftime("%H:%M"),
            "end_time": item.end_time.strftime("%H:%M"), "slot_duration_minutes": item.slot_duration_minutes,
            "break_minutes": item.break_minutes,
        } for item in schedule],
        "services": [{"id": item.id, "name": item.name, "price": item.price, "duration_minutes": item.duration_minutes}
                     for item in services],
    }


async def _accessible_coach(db: AsyncSession, coach_id: int) -> SportCoach | None:
    return await db.scalar(
        select(SportCoach)
        .join(SportOrganization, SportOrganization.id == SportCoach.organization_id)
        .where(SportCoach.id == coach_id, SportCoach.is_active.is_(True), SportOrganization.order_access())
    )


@router.post("/organizations/{slug}/coaches/{coach_id}/schedule")
async def update_coach_schedule(
    request: Request,
    slug: str,
    coach_id: int,
    data: SportCoachScheduleUpdate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Настройка окон тренера (статичные слоты по дням недели)."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    user, membership, coach_profile = await _gym_access(request, db, organization.id)
    # Тренер может настраивать своё расписание, владелец/админ — любого
    is_self = membership is None and coach_profile is not None and coach_profile.id == coach_id
    is_admin = _can_sport(membership, "manage_schedule")
    if not (is_self or is_admin):
        raise HTTPException(status_code=403, detail="Недостаточно прав для изменения графика тренера")
    if not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == coach_id, SportCoach.organization_id == organization.id,
        SportCoach.is_active.is_(True),
    )):
        raise HTTPException(404, "Тренер не найден")

    # Деактивируем предыдущие графики тренера
    existing = (
        await db.execute(select(SportCoachSchedule).where(SportCoachSchedule.coach_id == coach_id, SportCoachSchedule.window_date.is_(None)))
    ).scalars().all()
    for item in existing:
        item.is_active = False

    # Добавляем новые интервалы
    for item in data.schedules:
        sh, sm = map(int, item.start_time.split(":"))
        eh, em = map(int, item.end_time.split(":"))
        sched = SportCoachSchedule(
            coach_id=coach_id,
            day_of_week=item.day_of_week,
            start_time=time(sh, sm),
            end_time=time(eh, em),
            slot_duration_minutes=item.slot_duration_minutes,
            break_minutes=item.break_minutes,
            is_active=True,
        )
        db.add(sched)
    await db.commit()
    return {"ok": True, "count": len(data.schedules)}


async def _own_coach_windows(request, db, slug, *, lock=False):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    _, _, coach = await _gym_access(request, db, club.id)
    if coach is None:
        raise HTTPException(403, "Доступно только тренеру клуба")
    if lock:
        await db.execute(select(SportCoach.id).where(SportCoach.id == coach.id).with_for_update())
    return club, coach


@router.get("/organizations/{slug}/manage/individual-windows")
async def list_dated_coach_windows(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    club, coach = await _own_coach_windows(request, db, slug)
    windows = (await db.execute(select(SportCoachSchedule, SportService.name, SportVenue.address)
        .join(SportService, SportService.id == SportCoachSchedule.service_id)
        .outerjoin(SportVenue, SportVenue.id == SportCoachSchedule.venue_id)
        .where(SportCoachSchedule.coach_id == coach.id, SportCoachSchedule.is_active.is_(True),
               SportCoachSchedule.window_date >= datetime.now(sport_club_timezone(club)).date())
        .order_by(SportCoachSchedule.window_date, SportCoachSchedule.start_time))).all()
    services = (await db.scalars(select(SportService).where(
        SportService.organization_id == club.id, SportService.is_active.is_(True),
        or_(SportService.coach_id == coach.id, SportService.coach_id.is_(None)),
    ))).all()
    return {"windows": [{"id": row.id, "day": row.window_date, "start": row.start_time.strftime("%H:%M"),
                          "end": row.end_time.strftime("%H:%M"), "service": service, "gym": venue}
                         for row, service, venue in windows],
            "services": [{"id": service.id, "name": service.name} for service in services]}


async def _sport_dated_venue(db, coach_id, service_id, start_time):
    return await db.scalar(select(SportVenue.address).join(
        SportCoachSchedule, SportCoachSchedule.venue_id == SportVenue.id,
    ).where(SportCoachSchedule.coach_id == coach_id, SportCoachSchedule.service_id == service_id,
            SportCoachSchedule.window_date == start_time.date(),
            SportCoachSchedule.start_time == start_time.time(), SportCoachSchedule.is_active.is_(True)).limit(1))


def _window_bookings(coach_id, day, start, end):
    return select(SportBooking.id).where(
        SportBooking.coach_id == coach_id, SportBooking.status.in_(["pending", "new", "confirmed", "came", "no_show"]),
        SportBooking.start_time < datetime.combine(day, end),
        SportBooking.end_time > datetime.combine(day, start),
    ).limit(1)


@router.post("/organizations/{slug}/manage/individual-windows", status_code=201)
async def add_dated_coach_window(request: Request, slug: str, data: SportDatedCoachWindow,
                                db: AsyncSession = Depends(get_db)):
    from app.services.sport_booking_service import _coach_day

    club, coach = await _own_coach_windows(request, db, slug, lock=True)
    service = None
    if data.service_id:
        service = await db.scalar(select(SportService).where(
            SportService.id == data.service_id, SportService.organization_id == club.id, SportService.is_active.is_(True),
            or_(SportService.coach_id == coach.id, SportService.coach_id.is_(None)),
        ))
        if service is None:
            raise HTTPException(404, "Услуга не найдена")
    elif not data.name or not data.name.strip():
        raise HTTPException(400, "Укажите название тренировки")
    if data.venue_id is not None and not await db.scalar(select(SportVenue.id).where(
        SportVenue.id == data.venue_id, SportVenue.organization_id == club.id, SportVenue.is_active.is_(True),
    )):
        raise HTTPException(404, "Зал не найден")
    starts = datetime.combine(data.day, data.start_time)
    ends = datetime.combine(data.day, data.end_time)
    duration = int((ends - starts).total_seconds() // 60)
    if starts.tzinfo or ends.tzinfo or duration < 1 or duration > 240 or (service and duration < service.duration_minutes):
        raise HTTPException(400, "Окно должно вмещать выбранную услугу")
    context = await _coach_day(db, coach.id, data.day)
    if context is None or starts <= context[0] or any(data.start_time < end and data.end_time > start for start, end in context[1]):
        raise HTTPException(409, "Время закрыто или пересекается с групповой тренировкой")
    if data.venue_id is not None and await db.scalar(select(SportScheduleClosure.id).where(
        SportScheduleClosure.venue_id == data.venue_id, SportScheduleClosure.date == data.day,
        or_(SportScheduleClosure.coach_id == coach.id, SportScheduleClosure.coach_id.is_(None)),
    ).limit(1)):
        raise HTTPException(409, "Зал закрыт на эту дату")
    if await db.scalar(_window_bookings(coach.id, data.day, data.start_time, data.end_time)) or await db.scalar(
        select(SportCoachSchedule.id).where(
            SportCoachSchedule.coach_id == coach.id, SportCoachSchedule.window_date == data.day,
            SportCoachSchedule.is_active.is_(True), SportCoachSchedule.start_time < data.end_time,
            SportCoachSchedule.end_time > data.start_time,
        ).limit(1)
    ):
        raise HTTPException(409, "Время пересекается с другим окном или записью")
    if service is None:
        service = SportService(organization_id=club.id, coach_id=coach.id, name=data.name.strip(),
                               description="dated-window", price=0, duration_minutes=duration)
        db.add(service)
        await db.flush()
    entry = SportCoachSchedule(coach_id=coach.id, window_date=data.day, day_of_week=data.day.weekday(),
                              start_time=data.start_time, end_time=data.end_time, service_id=service.id,
                              venue_id=data.venue_id, slot_duration_minutes=service.duration_minutes, break_minutes=0)
    db.add(entry)
    await db.commit()
    return {"id": entry.id}


@router.patch("/organizations/{slug}/manage/individual-windows/{window_id}")
async def rename_dated_coach_window(request: Request, slug: str, window_id: int, data: SportDatedWindowName,
                                    db: AsyncSession = Depends(get_db)):
    club, coach = await _own_coach_windows(request, db, slug, lock=True)
    entry = await db.scalar(select(SportCoachSchedule).where(
        SportCoachSchedule.id == window_id, SportCoachSchedule.coach_id == coach.id,
        SportCoachSchedule.window_date.is_not(None), SportCoachSchedule.is_active.is_(True)))
    if entry is None:
        raise HTTPException(404, "Окно не найдено")
    if not data.name.strip():
        raise HTTPException(400, "Укажите название тренировки")
    if await db.scalar(_window_bookings(coach.id, entry.window_date, entry.start_time, entry.end_time)):
        raise HTTPException(409, "Нельзя изменить название окна с записью")
    old = await db.get(SportService, entry.service_id)
    service = SportService(organization_id=club.id, coach_id=coach.id, name=data.name.strip(),
                           description="dated-window", price=old.price, duration_minutes=old.duration_minutes)
    db.add(service)
    await db.flush()
    entry.service_id = service.id
    if old.description == "dated-window":
        old.is_active = False
    await db.commit()
    return {"ok": True}


@router.delete("/organizations/{slug}/manage/individual-windows/{window_id}")
async def remove_dated_coach_window(request: Request, slug: str, window_id: int, db: AsyncSession = Depends(get_db)):
    _, coach = await _own_coach_windows(request, db, slug, lock=True)
    entry = await db.scalar(select(SportCoachSchedule).where(
        SportCoachSchedule.id == window_id, SportCoachSchedule.coach_id == coach.id,
        SportCoachSchedule.window_date.is_not(None), SportCoachSchedule.is_active.is_(True),
    ))
    if entry is None:
        raise HTTPException(404, "Окно не найдено")
    if await db.scalar(_window_bookings(coach.id, entry.window_date, entry.start_time, entry.end_time)):
        raise HTTPException(409, "Сначала перенесите или отмените существующую запись")
    entry.is_active = False
    await db.commit()
    return {"ok": True}


@router.get("/coaches/{coach_id}/available-slots")
async def get_coach_available_slots(
    coach_id: int,
    date_str: str = Query(..., alias="date"),
    service_id: int | None = Query(None, ge=1),
    duration_minutes: int = Query(60, ge=1, le=240),
    db: AsyncSession = Depends(get_db),
):
    """Получить свободные окна тренера на указанную дату."""
    from app.services.sport_booking_service import SportBookingService
    if await _accessible_coach(db, coach_id) is None:
        raise HTTPException(status_code=404, detail="Тренер не найден")
    try:
        target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Неверный формат даты (ожидается ГГГГ-ММ-ДД)")

    slots = await SportBookingService.get_coach_available_slots(
        db=db,
        coach_id=coach_id,
        target_date=target_date,
        duration_minutes=duration_minutes, service_id=service_id,
    )
    return {"coach_id": coach_id, "date": date_str, "slots": slots}


@router.post("/organizations/{slug}/manage/services")
async def create_sport_service(
    request: Request,
    slug: str,
    data: SportServiceCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Добавление индивидуальной услуги тренера/клуба."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_coaches"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления услуг")

    if data.coach_id is not None and not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == data.coach_id, SportCoach.organization_id == organization.id, SportCoach.is_active.is_(True),
    )):
        raise HTTPException(404, "Тренер не найден")
    if not data.name.strip():
        raise HTTPException(400, "Укажите название услуги")
    service = SportService(
        organization_id=organization.id,
        coach_id=data.coach_id,
        name=data.name.strip(),
        description=data.description.strip(),
        price=data.price,
        duration_minutes=data.duration_minutes,
    )
    db.add(service)
    await db.commit()
    await db.refresh(service)
    return {"ok": True, "id": service.id, "name": service.name, "price": service.price}


@router.post("/organizations/{slug}/book-coach", status_code=201)
@limiter.limit("5/minute")
async def book_coach_slot(
    request: Request,
    slug: str,
    data: SportCoachBookingCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Индивидуальная запись к тренеру на услугу по слотам (алгоритм как в бьюти)."""
    from app.services.sport_booking_service import SportBookingService, commit_sport_booking, SportSlotTakenError

    if not data.pd_consent:
        raise HTTPException(400, "Необходимо согласие на обработку персональных данных")
    phone = try_normalize_phone(data.phone)
    if phone is None:
        raise HTTPException(status_code=400, detail="Некорректный номер телефона")
    if data.consent_version != LEGAL_VERSION:
        raise HTTPException(
            status_code=400,
            detail="Версия согласия устарела. Обновите страницу и подтвердите согласие ещё раз.",
        )

    organization = (
        await db.execute(
            select(SportOrganization).where(
                SportOrganization.slug == slug,
                SportOrganization.is_published.is_(True), SportOrganization.order_access(),
            )
        )
    ).scalar_one_or_none()
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    request_key = str(data.request_key) if data.request_key else None
    if existing := await _sport_booking_replay(db, organization, request_key, phone, individual=True):
        return {"ok": True, "booking_id": existing.id, "status": existing.status,
                "gym": existing.requested_gym, "service": existing.requested_discipline}

    # Проверяем тренера
    coach = (
        await db.execute(
            select(SportCoach).where(
                SportCoach.id == data.coach_id,
                SportCoach.organization_id == organization.id,
                SportCoach.is_active.is_(True),
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if coach is None:
        raise HTTPException(status_code=404, detail="Тренер не найден в данном клубе")

    # Проверяем услугу
    service = (
        await db.execute(
            select(SportService).where(
                SportService.id == data.service_id,
                SportService.organization_id == organization.id,
                or_(SportService.coach_id == coach.id, SportService.coach_id.is_(None)),
                SportService.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if service is None:
        raise HTTPException(status_code=404, detail="Услуга не найдена")

    selected_plan = None
    if data.plan_code:
        plan = await db.scalar(select(SportMembershipPlan).where(
            SportMembershipPlan.organization_id == organization.id,
            SportMembershipPlan.code == data.plan_code,
            SportMembershipPlan.is_active.is_(True),
        ))
        if plan is None or _sport_plan_kind(plan) != "individual" or (service.id not in plan.service_ids and service.description != "dated-window"):
            raise HTTPException(400, "Тариф не подходит для выбранной услуги")
        selected_plan = {"id": plan.code, "name": plan.name, "price": plan.price}

    selected_participant = None
    if data.participant_id is not None:
        verified = await get_current_user_from_cookie(request, db)
        if verified is None or verified.is_guest or verified.phone != phone:
            raise HTTPException(403, "Войдите с номером представителя")
        selected_participant = await db.scalar(select(SportParticipant).where(
            SportParticipant.id == data.participant_id, SportParticipant.organization_id == organization.id,
            SportParticipant.user_id == verified.id,
        ))
        if selected_participant is None:
            raise HTTPException(404, "Участник не найден")
    audience = "minor" if selected_participant and selected_participant.kind == "child" else "adult"
    agreement = training_agreements(organization.training_agreements, use_sparta_defaults=slug == "sparta").get(audience)
    accepted_agreement = None
    if agreement:
        if not data.statement_consent:
            raise HTTPException(400, "Подтвердите согласие на посещение тренировок")
        if data.statement_version != agreement["version"]:
            raise HTTPException(409, "Согласие изменилось. Обновите страницу и прочитайте новый текст.")
        accepted_agreement = {**agreement, "audience": audience, "accepted_at": datetime.now(timezone.utc).isoformat()}

    start_time = data.start_time.replace(tzinfo=None)
    now = datetime.now(sport_club_timezone(organization)).replace(tzinfo=None)
    if start_time <= now:
        raise HTTPException(status_code=400, detail="Нельзя записаться на прошедшее время")

    # Проверяем доступность слота по алгоритму
    is_available = await SportBookingService.is_slot_available(
        db=db,
        coach_id=coach.id,
        start_time=start_time,
        duration_minutes=service.duration_minutes, service_id=service.id,
    )
    if not is_available:
        raise HTTPException(status_code=409, detail="Это время уже занято или тренер не работает в этот интервал")

    end_time = start_time + timedelta(minutes=service.duration_minutes)

    venue_address = await _sport_dated_venue(db, coach.id, service.id, start_time)

    user = (await db.execute(select(User).where(User.phone == phone))).scalar_one_or_none()
    if user is None:
        user = User(
            phone=phone,
            full_name=data.name,
            hashed_password=get_password_hash(secrets.token_hex(32)),
            role=UserRole.CLIENT,
            is_active=True,
            is_guest=True,
        )
        db.add(user)
        await db.flush()

    participant_id = selected_participant.id if selected_participant else await _sport_participant(db, organization, user, "self", data.name, None)
    booking = SportBooking(
        request_key=request_key,
        organization_id=organization.id,
        coach_id=coach.id,
        service_id=service.id,
        participant_id=participant_id,
        client_id=user.id,
        contact_name=data.name,
        contact_email=str(data.email) if data.email else None,
        participant=selected_participant.kind if selected_participant else "self",
        child_name=selected_participant.name if audience == "minor" else None,
        child_age=selected_participant.age if audience == "minor" else None,
        kind="individual",
        selected_plan=selected_plan,
        training_agreement=accepted_agreement,
        start_time=start_time,
        end_time=end_time,
        price=selected_plan["price"] if selected_plan else service.price,
        requested_date=start_time.date(),
        requested_gym=venue_address or organization.name,
        requested_discipline=service.name,
        status="pending",
    )
    db.add(booking)
    try:
        await db.flush()
        await stage_sport_notification(db, organization, booking, "created")
        await commit_sport_booking(db, booking)
    except (SportSlotTakenError, IntegrityError):
        await db.rollback()
        raise HTTPException(status_code=409, detail="Этот слот только что заняли — выберите другое время")

    await record_consent(
        db,
        document=ConsentDocument.PD_CONSENT,
        version=data.consent_version,
        source="sport_coach_booking",
        user_id=user.id,
        phone=phone,
        request=request,
    )

    return {
        "ok": True,
        "booking_id": booking.id,
        "coach": coach.name,
        "service": service.name,
        "gym": booking.requested_gym,
        "start_time": booking.start_time.isoformat(),
        "price": booking.price,
        "status": booking.status,
    }


@router.delete("/organizations/{slug}/manage/gallery/{image_id}")
async def delete_sport_gallery_image(
    request: Request,
    slug: str,
    image_id: int,
    db: AsyncSession = Depends(get_db),
):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "edit_site"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления фото")
    image = (await db.execute(
        select(SportGalleryImage).where(
            SportGalleryImage.id == image_id,
            SportGalleryImage.organization_id == organization.id,
        )
    )).scalar_one_or_none()
    if image is None:
        raise HTTPException(status_code=404, detail="Фотография не найдена")
    image.is_active = False
    await db.commit()
    delete_stored(image.image_url)
    return {"ok": True}


# ==========================================
# 1. ЗАКРЫТИЯ КАЛЕНДАРЯ / ВЫХОДНЫЕ ТРЕНЕРОВ
# ==========================================

@router.get("/organizations/{slug}/manage/schedule/export", include_in_schema=False)
async def export_sport_schedule(request: Request, slug: str, start: date, end: date,
                                format: Literal["xlsx", "print", "pdf"] = "xlsx",
                                gym: str = "", coach_name: str = "",
                                kind: Literal["all", "regular", "individual"] = "all",
                                db: AsyncSession = Depends(get_db)):
    club = await _organization(db, slug, published_only=False)
    if club is None:
        raise HTTPException(404, "Клуб не найден")
    _, member, coach = await _gym_access(request, db, club.id)
    if not (_can_sport(member, "manage_schedule") or (member is None and coach is not None)):
        raise HTTPException(403, "Нет доступа к расписанию")
    if not 0 <= (end - start).days <= 90:
        raise HTTPException(422, "Выберите период до 91 дня")
    query = select(SportTraining).where(SportTraining.organization_id == club.id, SportTraining.is_active.is_(True))
    if member is None:
        query = query.where(SportTraining.coach_id == coach.id)
    if gym:
        query = query.where(SportTraining.gym == gym)
    if coach_name:
        query = query.where(SportTraining.coach == coach_name)
    trainings = (await db.scalars(query)).all() if kind != "individual" else []
    bookings = []
    see_bookings = _can_sport(member, "manage_bookings") or member is None
    if see_bookings:
        bookings = (await db.scalars(select(SportBooking).where(
            SportBooking.organization_id == club.id, SportBooking.requested_date.between(start, end),
            *((or_(SportBooking.coach_id == coach.id, SportBooking.training_id.in_([item.id for item in trainings])),) if member is None else ()),
        ))).all()
    training_ids = [item.id for item in trainings]
    exceptions = set((await db.execute(select(SportTrainingException.training_id, SportTrainingException.class_date).where(
        SportTrainingException.training_id.in_(training_ids), SportTrainingException.class_date.between(start, end),
        SportTrainingException.is_cancelled.is_(True),
    ))).all())
    closures = (await db.scalars(select(SportScheduleClosure).where(
        SportScheduleClosure.organization_id == club.id, SportScheduleClosure.date.between(start, end),
    ))).all()
    report = [("Дата", "Время", "Занятие", "Зал", "Тренер", "Статус", "Записей", "Посещений")]
    counts = Counter((item.training_id, item.requested_date) for item in bookings if item.status != "cancelled")
    visits = Counter((item.training_id, item.requested_date) for item in bookings if item.status == "came")
    rows = []
    for day_offset in range((end - start).days + 1):
        day = start + timedelta(days=day_offset)
        for item in trainings:
            if (day.weekday() + 1) % 7 in item.weekdays:
                key = (item.id, day)
                cancelled = key in exceptions or any(
                    closure.date == day and closure.coach_id in (None, item.coach_id)
                    and closure.venue_id in (None, item.venue_id) for closure in closures
                )
                rows.append((day, item.start_time.strftime("%H:%M"), item.discipline, item.gym, item.coach,
                             "Отменено" if cancelled else "По расписанию",
                             counts[key] if see_bookings else None, visits[key] if see_bookings else None))
    if kind != "regular":
        names = dict((await db.execute(select(SportCoach.id, SportCoach.name).where(SportCoach.organization_id == club.id))).all())
        for item in bookings:
            name = names.get(item.coach_id, "")
            if item.kind == "individual" and (not gym or item.requested_gym == gym) and (not coach_name or name == coach_name):
                rows.append((item.requested_date, _sport_booking_time(item, None), item.requested_discipline,
                             item.requested_gym, name, {"cancelled": "Отменено", "confirmed": "Подтверждено",
                             "came": "Пришёл", "no_show": "Не пришёл"}.get(item.status, "Ожидает подтверждения"),
                             int(item.status != "cancelled"), int(item.status == "came")))
    report.extend(sorted(rows, key=lambda row: (row[0], row[1] or "")))
    return _sport_table_export(format, "Расписание", report)


@router.get("/organizations/{slug}/closures")
async def list_sport_closures(request: Request, slug: str, db: AsyncSession = Depends(get_db)):
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(404, "Спортивная организация не найдена")
    _, membership, coach = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_schedule") and coach is None:
        raise HTTPException(403, "Недостаточно прав")
    query = select(SportScheduleClosure).where(
        SportScheduleClosure.organization_id == organization.id,
        SportScheduleClosure.date >= datetime.now(sport_club_timezone(organization)).date(),
    ).order_by(SportScheduleClosure.date).limit(500)
    if membership is None:
        query = query.where(SportScheduleClosure.coach_id == coach.id)
    rows = (await db.execute(query)).scalars().all()
    return [{"id": row.id, "coach_id": row.coach_id, "venue_id": row.venue_id,
             "date": row.date.isoformat(), "reason": row.reason} for row in rows]

@router.post("/organizations/{slug}/closures")
async def create_sport_closure(
    request: Request,
    slug: str,
    data: SportScheduleClosureCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Добавить закрытую дату (отпуск тренера или закрытие зала/клуба)."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_schedule"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для установки закрытых дат")
    if data.coach_id is not None and not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == data.coach_id, SportCoach.organization_id == organization.id,
    )):
        raise HTTPException(404, "Тренер не найден")
    if data.venue_id is not None and not await db.scalar(select(SportVenue.id).where(
        SportVenue.id == data.venue_id, SportVenue.organization_id == organization.id,
    )):
        raise HTTPException(404, "Зал не найден")

    last = data.date_to or data.date
    if last < data.date or (last - data.date).days > 90:
        raise HTTPException(400, "Период должен быть от 1 до 91 дня")
    if data.reason.strip() == "Отпуск" and data.date < datetime.now(sport_club_timezone(organization)).date():
        raise HTTPException(400, "Дата начала отпуска уже прошла")
    existing = set((await db.scalars(select(SportScheduleClosure.date).where(
        SportScheduleClosure.organization_id == organization.id,
        SportScheduleClosure.coach_id == data.coach_id,
        SportScheduleClosure.venue_id == data.venue_id,
        SportScheduleClosure.date >= data.date,
        SportScheduleClosure.date <= last,
    ))).all())
    new_closures = []
    for offset in range((last - data.date).days + 1):
        closed_date = data.date + timedelta(days=offset)
        if closed_date not in existing:
            closure = SportScheduleClosure(
                organization_id=organization.id, coach_id=data.coach_id,
                venue_id=data.venue_id, date=closed_date, reason=data.reason.strip(),
            )
            db.add(closure)
            new_closures.append(closure)
    await db.flush()
    closed_coach_name = await db.scalar(select(SportCoach.name).where(
        SportCoach.id == data.coach_id, SportCoach.organization_id == organization.id,
    )) if data.coach_id is not None else None
    coach_scope = SportTraining.coach_id == data.coach_id
    if closed_coach_name and await db.scalar(select(func.count(SportCoach.id)).where(
        SportCoach.organization_id == organization.id, SportCoach.name == closed_coach_name,
    )) == 1:
        coach_scope = or_(coach_scope, SportTraining.coach_id.is_(None) & (SportTraining.coach == closed_coach_name))
    affected_trainings = select(SportTraining.id).where(
        SportTraining.organization_id == organization.id,
        *((coach_scope,) if data.coach_id is not None else ()),
        *((SportTraining.venue_id == data.venue_id,) if data.venue_id is not None else ()),
    )
    affected = [SportBooking.training_id.in_(affected_trainings)]
    if data.venue_id is None:
        individual = SportBooking.training_id.is_(None) & (SportBooking.kind == "individual")
        if data.coach_id is not None:
            individual &= SportBooking.coach_id == data.coach_id
        affected.append(individual)
    cancelled_bookings = (await db.scalars(update(SportBooking).where(
        SportBooking.organization_id == organization.id,
        or_(*affected),
        SportBooking.requested_date >= data.date,
        SportBooking.requested_date <= last,
        SportBooking.status.in_(["pending", "new", "confirmed", "no_show"]),
    ).values(status="cancelled", cancelled_by="club", cancellation_reason=data.reason.strip()).returning(SportBooking))).all()
    for booking in cancelled_bookings:
        await stage_sport_notification(db, organization, booking, "cancelled")
    await db.commit()
    return {"ok": True, "id": new_closures[0].id if new_closures else None,
            "date": data.date.isoformat(), "date_to": last.isoformat(),
            "reason": data.reason.strip(), "cancelled_bookings": len(cancelled_bookings),
            "to_notify": [{"id": booking.id, "name": booking.child_name or booking.contact_name,
                           "date": booking.requested_date, "gym": booking.requested_gym}
                          for booking in cancelled_bookings]}


@router.delete("/organizations/{slug}/closures/{closure_id}")
async def delete_sport_closure(
    request: Request,
    slug: str,
    closure_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Удалить закрытую дату."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_schedule"):
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    closure = (await db.execute(
        select(SportScheduleClosure).where(
            SportScheduleClosure.id == closure_id,
            SportScheduleClosure.organization_id == organization.id,
        )
    )).scalar_one_or_none()
    if closure is None:
        raise HTTPException(status_code=404, detail="Запись о закрытии не найдена")
    await db.delete(closure)
    await db.commit()
    return {"ok": True}


# ==========================================
# 2. ПЕРЕНОС И ОТМЕНА ЗАПИСЕЙ КЛИЕНТОМ / КЛУБОМ
# ==========================================

@router.post("/organizations/{slug}/bookings/{booking_id}/cancel")
async def cancel_sport_booking(
    request: Request,
    slug: str,
    booking_id: int,
    reason: str = Form("", max_length=255),
    db: AsyncSession = Depends(get_db),
):
    """Отмена брони клиентом или администрацией."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    user, membership, coach = await _gym_access(request, db, organization.id)

    booking = (await db.execute(
        select(SportBooking).where(
            SportBooking.id == booking_id,
            SportBooking.organization_id == organization.id,
        ).with_for_update()
    )).scalar_one_or_none()
    if booking is None:
        raise HTTPException(status_code=404, detail="Запись не найдена")

    # Клиент может отменить свою запись, сотрудник — запись своего клуба при наличии права.
    is_client = booking.client_id == user.id
    is_staff = _can_sport(membership, "manage_bookings")
    is_coach = coach is not None and booking.training_id is None and booking.coach_id == coach.id
    if not (is_client or is_staff or is_coach):
        raise HTTPException(status_code=403, detail="Недостаточно прав для отмены записи")

    if booking.status != "cancelled":
        booking.status = "cancelled"
        booking.cancelled_by = "client" if is_client else "club"
        booking.cancellation_reason = reason.strip() or None
        await stage_sport_notification(db, organization, booking, "cancelled")
        if not is_client and booking.service_id is not None:
            await stage_sport_notification(db, organization, booking, "cancelled", client_only=True)
    await db.commit()
    return {"ok": True, "status": "cancelled"}


@router.post("/organizations/{slug}/bookings/{booking_id}/reschedule")
async def reschedule_sport_booking(
    request: Request,
    slug: str,
    booking_id: int,
    data: SportBookingReschedule = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Перенос индивидуальной брони на новое время с проверкой слота."""
    from app.services.sport_booking_service import SportBookingService, commit_sport_booking, SportSlotTakenError

    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    user, membership, coach = await _gym_access(request, db, organization.id)

    booking = (await db.execute(
        select(SportBooking).where(
            SportBooking.id == booking_id,
            SportBooking.organization_id == organization.id,
        ).with_for_update()
    )).scalar_one_or_none()
    if booking is None:
        raise HTTPException(status_code=404, detail="Запись не найдена")

    is_client = booking.client_id == user.id
    is_staff = _can_sport(membership, "manage_bookings")
    is_coach = coach is not None and booking.training_id is None and booking.coach_id == coach.id
    if not (is_client or is_staff or is_coach):
        raise HTTPException(status_code=403, detail="Недостаточно прав для переноса")

    new_start = data.new_start_time.replace(tzinfo=None)
    if booking.status not in {"pending", "new", "confirmed"}:
        raise HTTPException(409, "Эта запись больше не активна")
    if new_start <= datetime.now(sport_club_timezone(organization)).replace(tzinfo=None):
        raise HTTPException(status_code=400, detail="Нельзя перенести на прошедшее время")

    duration = 60
    if booking.service_id:
        service_dur = await db.scalar(select(SportService.duration_minutes).where(SportService.id == booking.service_id))
        if service_dur:
            duration = service_dur

    if booking.coach_id:
        await db.execute(select(SportCoach.id).where(SportCoach.id == booking.coach_id).with_for_update())
        is_available = await SportBookingService.is_slot_available(
            db=db,
            coach_id=booking.coach_id,
            start_time=new_start,
            duration_minutes=duration,
            exclude_booking_id=booking.id, service_id=booking.service_id,
        )
        if not is_available:
            raise HTTPException(status_code=409, detail="Новое время недоступно или занято")

    if booking.start_time == new_start:
        return {"ok": True, "booking_id": booking.id, "start_time": new_start.isoformat()}
    booking.start_time = new_start
    booking.end_time = new_start + timedelta(minutes=duration)
    booking.requested_date = new_start.date()
    if booking.coach_id is not None and booking.service_id is not None:
        booking.requested_gym = await _sport_dated_venue(db, booking.coach_id, booking.service_id, new_start) or organization.name
    try:
        await stage_sport_notification(db, organization, booking, "rescheduled")
        if not is_client and booking.service_id is not None:
            await stage_sport_notification(db, organization, booking, "rescheduled", client_only=True)
        await commit_sport_booking(db, booking)
    except SportSlotTakenError:
        raise HTTPException(status_code=409, detail="Время только что заняли")

    return {"ok": True, "booking_id": booking.id, "start_time": booking.start_time.isoformat()}


# ==========================================
# 3. ОТЗЫВЫ О КЛУБЕ И ТРЕНЕРАХ
# ==========================================

@router.post("/organizations/{slug}/reviews")
async def create_sport_review(
    request: Request,
    slug: str,
    data: SportReviewCreate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Оставить отзыв о клубе или тренере."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    user = await get_current_user_from_cookie(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Войдите, чтобы оставить отзыв")

    review = SportReview(
        organization_id=organization.id,
        coach_id=data.coach_id,
        client_id=user.id,
        booking_id=data.booking_id,
        rating=data.rating,
        comment=data.comment.strip(),
    )
    db.add(review)
    await db.commit()
    await db.refresh(review)
    return {"ok": True, "id": review.id, "rating": review.rating, "comment": review.comment}


@router.get("/organizations/{slug}/reviews")
async def get_sport_reviews(
    slug: str,
    coach_id: Optional[int] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Список опубликованных отзывов о клубе или тренере."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")

    query = select(SportReview, User.full_name).join(User, User.id == SportReview.client_id).where(
        SportReview.organization_id == organization.id,
        SportReview.is_published.is_(True),
    )
    if coach_id is not None:
        query = query.where(SportReview.coach_id == coach_id)

    rows = (await db.execute(query.order_by(SportReview.created_at.desc()))).all()
    return [
        {
            "id": r.SportReview.id,
            "author": r.full_name or "Клиент",
            "rating": r.SportReview.rating,
            "comment": r.SportReview.comment,
            "admin_response": r.SportReview.admin_response,
            "created_at": r.SportReview.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/organizations/{slug}/reviews/{review_id}/reply")
async def reply_sport_review(
    request: Request,
    slug: str,
    review_id: int,
    data: SportReviewReply = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Ответ администрации на отзыв."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_reviews"):
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    review = (await db.execute(
        select(SportReview).where(
            SportReview.id == review_id,
            SportReview.organization_id == organization.id,
        )
    )).scalar_one_or_none()
    if review is None:
        raise HTTPException(status_code=404, detail="Отзыв не найден")

    review.admin_response = data.admin_response.strip()
    await db.commit()
    return {"ok": True, "admin_response": review.admin_response}


# ==========================================
# 4. РАСЧЕТ ЗАРПЛАТЫ И СТАВОК ТРЕНЕРОВ (PAYROLL)
# ==========================================

@router.post("/organizations/{slug}/coaches/{coach_id}/payroll")
async def update_coach_payroll_settings(
    request: Request,
    slug: str,
    coach_id: int,
    data: SportCoachPayrollUpdate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Настройка ставки/процента вознаграждения тренера."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    _, membership, _ = await _gym_access(request, db, organization.id)
    if not _can_sport(membership, "manage_payroll"):
        raise HTTPException(403, "Нет прав для настройки вознаграждений")
    if not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == coach_id, SportCoach.organization_id == organization.id,
    )):
        raise HTTPException(404, "Тренер не найден")

    payroll = (await db.execute(
        select(SportCoachPayroll).where(
            SportCoachPayroll.coach_id == coach_id,
            SportCoachPayroll.organization_id == organization.id,
        )
    )).scalar_one_or_none()

    if payroll is None:
        payroll = SportCoachPayroll(
            organization_id=organization.id,
            coach_id=coach_id,
            commission_percent=data.commission_percent,
            base_rate_per_session=data.base_rate_per_session,
            bonus=data.bonus,
            notes=data.notes,
        )
        db.add(payroll)
    else:
        payroll.commission_percent = data.commission_percent
        payroll.base_rate_per_session = data.base_rate_per_session
        payroll.bonus = data.bonus
        payroll.notes = data.notes

    await db.commit()
    await db.refresh(payroll)
    return {
        "ok": True,
        "coach_id": coach_id,
        "commission_percent": payroll.commission_percent,
        "base_rate_per_session": payroll.base_rate_per_session,
        "bonus": payroll.bonus,
    }


@router.get("/organizations/{slug}/coaches/{coach_id}/payroll/summary")
async def get_coach_payroll_summary(
    request: Request,
    slug: str,
    coach_id: int,
    start: date | None = None,
    end: date | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Сводка по заработанному вознаграждению тренера за проведённые тренировки."""
    organization = await _organization(db, slug, published_only=False)
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    user, membership, coach_profile = await _gym_access(request, db, organization.id)
    is_mgmt = _can_sport(membership, "manage_payroll")
    is_self = coach_profile is not None and coach_profile.id == coach_id
    if not (is_mgmt or is_self):
        raise HTTPException(status_code=403, detail="Недостаточно прав для просмотра финансовой сводки")
    if not await db.scalar(select(SportCoach.id).where(
        SportCoach.id == coach_id, SportCoach.organization_id == organization.id,
    )):
        raise HTTPException(404, "Тренер не найден")

    payroll = (await db.execute(
        select(SportCoachPayroll).where(
            SportCoachPayroll.coach_id == coach_id,
            SportCoachPayroll.organization_id == organization.id,
        )
    )).scalar_one_or_none()

    commission_pct = payroll.commission_percent if payroll else 50
    base_rate = payroll.base_rate_per_session if payroll else 0
    bonus = payroll.bonus if payroll else 0

    today = datetime.now(sport_club_timezone(organization)).date()
    end = end or today
    start = start or end.replace(day=1)
    if start > end:
        raise HTTPException(400, "Начало периода должно предшествовать окончанию")

    completed_bookings = (await db.execute(
        select(SportBooking)
        .outerjoin(SportTraining, SportTraining.id == SportBooking.training_id)
        .where(
            SportBooking.organization_id == organization.id,
            func.coalesce(SportBooking.attendance_coach_id, SportTraining.coach_id, SportBooking.coach_id) == coach_id,
            ~exists(select(SportTrainingException.id).where(
                SportTrainingException.training_id == SportBooking.training_id,
                SportTrainingException.class_date == SportBooking.requested_date,
                SportTrainingException.is_cancelled.is_(True),
            )),
            SportBooking.status == "came",
            SportBooking.requested_date.between(start, min(end, today)),
        )
        .order_by(SportBooking.requested_date, SportBooking.start_time, SportBooking.id)
    )).scalars().all()

    sessions = {}
    for booking in completed_bookings:
        key = ("group", booking.training_id, booking.requested_date) if booking.training_id else ("individual", booking.id)
        session = sessions.setdefault(key, {
            "date": booking.requested_date, "gym": booking.requested_gym,
            "discipline": booking.requested_discipline, "base": base_rate,
            "booking_ids": [], "revenue": 0,
        })
        session["booking_ids"].append(booking.id)
        session["revenue"] += booking.price or 0

    total_sessions = len(sessions)
    total_revenue = sum(session["revenue"] for session in sessions.values())
    earned_commission = total_revenue * commission_pct // 100
    earned_base = total_sessions * base_rate
    total_payout = earned_commission + earned_base + bonus

    return {
        "coach_id": coach_id,
        "start": start,
        "end": end,
        "sessions": list(sessions.values()),
        "total_sessions": total_sessions,
        "total_revenue": total_revenue,
        "commission_percent": commission_pct,
        "earned_commission": earned_commission,
        "base_rate": base_rate,
        "earned_base": earned_base,
        "bonus": bonus,
        "notes": payroll.notes if payroll else "",
        "total_payout": total_payout,
    }


async def _validate_group_training_date(
    db: AsyncSession, organization: SportOrganization, training: SportTraining, booking_date: date,
) -> None:
    now = datetime.now(sport_club_timezone(organization))
    today = now.date()
    if booking_date < today:
        raise HTTPException(status_code=400, detail="Нельзя записаться на прошедшую дату")
    if booking_date > today + timedelta(days=14):
        raise HTTPException(status_code=400, detail="Запись доступна не более чем на 14 дней вперёд")
    if (booking_date.weekday() + 1) % 7 not in training.weekdays:
        raise HTTPException(status_code=400, detail="В этот день тренировка не проводится")
    if datetime.combine(booking_date, training.start_time, tzinfo=now.tzinfo) <= now:
        raise HTTPException(status_code=400, detail="Нельзя записаться на прошедшее время")
    cancelled = await db.scalar(
        select(SportTrainingException.id).where(
            SportTrainingException.training_id == training.id,
            SportTrainingException.class_date == booking_date,
            SportTrainingException.is_cancelled.is_(True),
        )
    )
    if cancelled is not None:
        raise HTTPException(status_code=409, detail="Эта тренировка отменена")
    coach_id = training.coach_id
    if coach_id is None:
        coach_id = await db.scalar(select(func.min(SportCoach.id)).where(
            SportCoach.organization_id == organization.id, SportCoach.name == training.coach,
        ).having(func.count(SportCoach.id) == 1))
    closed = await db.scalar(select(SportScheduleClosure.id).where(
        SportScheduleClosure.organization_id == organization.id,
        SportScheduleClosure.date == booking_date,
        or_(SportScheduleClosure.coach_id.is_(None), SportScheduleClosure.coach_id == coach_id),
        (SportScheduleClosure.venue_id.is_(None) | (SportScheduleClosure.venue_id == training.venue_id)),
    ))
    if closed is not None:
        raise HTTPException(status_code=409, detail="Тренировка отменена на эту дату")


@router.put("/organizations/{slug}/bookings/{booking_id}/training")
async def assign_sport_training(
    request: Request, slug: str, booking_id: int,
    training_id: str = Form(..., min_length=1, max_length=64),
    booking_date: date = Form(...),
    db: AsyncSession = Depends(get_db),
):
    organization = await _sport_clients_organization(request, db, slug)
    booking = await db.scalar(select(SportBooking).where(
        SportBooking.organization_id == organization.id, SportBooking.id == booking_id,
    ).with_for_update())
    if booking is None:
        raise HTTPException(404, "Заявка не найдена")
    if booking.status not in {"pending", "new", "confirmed"} or booking.service_id is not None:
        raise HTTPException(409, "Назначить занятие можно только для активной групповой заявки")

    training = await db.scalar(select(SportTraining).where(
        SportTraining.organization_id == organization.id,
        SportTraining.code == training_id,
        SportTraining.is_active.is_(True),
    ).with_for_update())
    if training is None:
        raise HTTPException(400, "Выбранная тренировка недоступна")
    await _validate_group_training_date(db, organization, training, booking_date)
    if booking.kind == "Пробное" and not training.accepts_trials:
        raise HTTPException(400, "На этом занятии не принимают пробные записи")
    if booking.training_id == training.id and booking.requested_date == booking_date:
        return {"ok": True}
    event = "rescheduled" if booking.training_id else "created"
    booking.training_id = training.id
    booking.requested_date = booking_date
    booking.start_time = datetime.combine(booking_date, training.start_time)
    booking.end_time = datetime.combine(booking_date, training.end_time)
    booking.requested_gym = training.gym
    booking.requested_discipline = training.discipline
    booking.status = "pending"
    await stage_sport_notification(db, organization, booking, event, training)
    await db.commit()
    return {"ok": True}


@router.post("/organizations/{slug}/bookings", status_code=201)
@limiter.limit("5/minute")
async def create_sport_booking(
    request: Request,
    slug: str,
    data: SportBookingCreate,
    db: AsyncSession = Depends(get_db),
):
    phone = try_normalize_phone(data.phone)
    if phone is None:
        raise HTTPException(status_code=400, detail="Некорректный номер телефона")
    if data.consent_version != LEGAL_VERSION:
        raise HTTPException(
            status_code=400,
            detail="Версия согласия устарела. Обновите страницу и подтвердите согласие ещё раз.",
        )

    organization = (
        await db.execute(
            select(SportOrganization).where(
                SportOrganization.slug == slug,
                SportOrganization.is_published.is_(True), SportOrganization.order_access(),
            )
        )
    ).scalar_one_or_none()
    if organization is None:
        raise HTTPException(status_code=404, detail="Спортивная организация не найдена")
    request_key = str(data.request_key) if data.request_key else None
    if existing := await _sport_booking_replay(db, organization, request_key, phone, individual=False):
        return {"booking_id": existing.id, "status": existing.status}
    if data.single_visit:
        raise HTTPException(422, "Разовое посещение оформляется в разделе оплаты")
    if slug == "sparta" and data.kind != "Пробное":
        if await get_current_user_from_cookie(request, db) is None:
            raise HTTPException(422, "На сайте клуба доступна запись на пробное занятие")
        _, membership, _ = await _gym_access(request, db, organization.id)
        if not _can_sport(membership, "manage_bookings"):
            raise HTTPException(422, "На сайте клуба доступна запись на пробное занятие")
    selected_plan = None
    names = (data.name, data.child_name or "") if data.participant == "child" else (data.name,)
    if slug == "sparta" and any(len(name.split()) < 2 for name in names):
        raise HTTPException(422, "Укажите фамилию и имя полностью, отчество — при наличии")
    if data.plan_code:
        plan = await db.scalar(select(SportMembershipPlan).where(
            SportMembershipPlan.organization_id == organization.id,
            SportMembershipPlan.code == data.plan_code,
            SportMembershipPlan.is_active.is_(True),
        ))
        if plan is None:
            raise HTTPException(400, "Выбранный тариф недоступен")
        if _sport_plan_kind(plan) != ("trial" if data.kind == "Пробное" else "group"):
            raise HTTPException(400, "Тариф не подходит для выбранной записи")
        selected_plan = {"id": plan.code, "name": plan.name, "price": plan.price}
    accepted_agreement = None
    audience = "minor" if data.participant == "child" else "adult"
    agreement = training_agreements(organization.training_agreements, use_sparta_defaults=slug == "sparta").get(audience)
    if agreement:
        if not data.statement_consent:
            raise HTTPException(400, "Подтвердите согласие на посещение тренировок")
        if data.statement_version != agreement["version"]:
            raise HTTPException(409, "Согласие изменилось. Обновите страницу и прочитайте новый текст.")
        accepted_agreement = {**agreement, "audience": audience, "accepted_at": datetime.now(timezone.utc).isoformat()}

    training = None
    if data.training_id:
        training = (
            await db.execute(
                select(SportTraining).where(
                    SportTraining.organization_id == organization.id,
                    SportTraining.code == data.training_id,
                    SportTraining.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if training is None:
            raise HTTPException(status_code=400, detail="Выбранная тренировка недоступна")

        assert data.booking_date is not None
        await _validate_group_training_date(db, organization, training, data.booking_date)
        if data.kind == "Пробное" and not training.accepts_trials:
            raise HTTPException(400, "На этом занятии не принимают пробные записи")
    else:
        if not organization.allow_time_requests:
            raise HTTPException(400, "Выберите занятие из расписания")
        today = datetime.now(sport_club_timezone(organization)).date()
        if data.booking_date is not None and data.booking_date < today:
            raise HTTPException(status_code=400, detail="Нельзя выбрать прошедшую дату")
        if data.booking_date is not None and data.booking_date > today + timedelta(days=14):
            raise HTTPException(status_code=400, detail="Запись доступна не более чем на 14 дней вперёд")
        gym_exists = await db.scalar(
            select(SportVenue.id).where(
                SportVenue.organization_id == organization.id,
                SportVenue.address == data.gym,
                SportVenue.is_active.is_(True),
            ).limit(1)
        )
        if gym_exists is None:
            raise HTTPException(status_code=400, detail="Зал этой организации не найден")

    user = (
        await db.execute(select(User).where(User.phone == phone))
    ).scalar_one_or_none()
    if user is None:
        user = User(
            phone=phone,
            full_name=data.name,
            hashed_password=get_password_hash(secrets.token_hex(32)),
            role=UserRole.CLIENT,
            is_active=True,
            is_guest=True,
        )
        db.add(user)
        await db.flush()
    elif user.is_guest and not user.full_name:
        user.full_name = data.name

    participant_name = data.child_name.strip() if data.participant == "child" and data.child_name else data.name
    if data.participant_id is not None:
        signed_in = await get_current_user_from_cookie(request, db)
        if signed_in is None or signed_in.id != user.id:
            raise HTTPException(403, "Войдите с номером телефона участника")
        participant = await db.scalar(select(SportParticipant).where(
            SportParticipant.id == data.participant_id, SportParticipant.organization_id == organization.id,
            SportParticipant.user_id == user.id, SportParticipant.kind == data.participant,
        ).with_for_update())
        if participant is None:
            raise HTTPException(404, "Участник не найден")
        participant.name = participant_name
        participant.age = data.child_age
        participant_id = participant.id
    else:
        participant_id = await _sport_participant(db, organization, user, data.participant, participant_name, data.child_age)

    booking = SportBooking(
        request_key=request_key,
        organization_id=organization.id,
        training_id=training.id if training else None,
        participant_id=participant_id,
        client_id=user.id,
        contact_name=data.name,
        participant=data.participant,
        child_name=data.child_name,
        child_age=data.child_age,
        contact_email=str(data.email) if data.email else None,
        training_agreement=accepted_agreement,
        experience=data.experience,
        kind=data.kind,
        requested_date=data.booking_date,
        selected_plan=selected_plan,
        price=500 if data.single_visit else None,
        requested_gym=training.gym if training else data.gym,
        requested_discipline=training.discipline if training else data.discipline,
        status="pending",
    )
    db.add(booking)
    if training is not None:
        await db.flush()
        await stage_sport_notification(db, organization, booking, "created", training)
    await db.commit()
    await db.refresh(booking)

    booking_id, user_id = booking.id, user.id
    await record_consent(
        db,
        document=ConsentDocument.PD_CONSENT,
        version=data.consent_version,
        source="sport_guest_booking",
        user_id=user_id,
        phone=phone,
        request=request,
    )
    return {"booking_id": booking_id, "status": "pending"}


@router.post("/business/apply")
@router.post("/business/my-gym")
async def apply_sport_business(
    request: Request,
    name: str = Form(...),
    city: str = Form(...),
    address: str = Form(...),
    phone: str = Form(...),
    email: str = Form(""),
    description: str = Form(""),
    pd_consent: str = Form(""),
    consent_version: str = Form(""),
    latitude: Optional[float] = Form(None),
    longitude: Optional[float] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    from fastapi.responses import HTMLResponse, RedirectResponse
    from app.models.models import ConsentDocument
    from app.services.consent_service import add_consents
    from app.services.notifications import notify_admins
    from app.web.auth import get_current_user_from_cookie
    from app.web.cities import RUSSIAN_CITIES
    from app.web.pages.register_gym import render_register_gym_page

    user = await get_current_user_from_cookie(request, db)
    if user is None:
        return RedirectResponse("/sport/login?redirect=%2Fsport%2Fbusiness%2Fregister-gym", status_code=303)

    if pd_consent != "1":
        return HTMLResponse(
            content=render_register_gym_page(
                user, error="Отметьте согласие на обработку персональных данных."
            ),
            status_code=400,
        )
    if consent_version != LEGAL_VERSION:
        return HTMLResponse(
            content=render_register_gym_page(
                user, error="Версия согласия устарела. Обновите страницу."
            ),
            status_code=400,
        )

    name, city, address = name.strip(), city.strip(), address.strip()
    if not name:
        return HTMLResponse(
            content=render_register_gym_page(user, error="Укажите название клуба или зала."),
            status_code=400,
        )

    if city not in RUSSIAN_CITIES:
        return HTMLResponse(
            content=render_register_gym_page(user, error="Выберите город из списка."),
            status_code=400,
        )

    if not address:
        return HTMLResponse(
            content=render_register_gym_page(user, error="Укажите адрес основного зала."),
            status_code=400,
        )

    normalized_phone = try_normalize_phone(phone)
    if normalized_phone is None:
        return HTMLResponse(
            content=render_register_gym_page(user, error="Проверьте номер телефона для связи."),
            status_code=400,
        )

    email = email.strip()
    description = description.strip()
    if (
        len(name) > 160 or len(city) > 100 or len(address) > 300
        or len(normalized_phone) > 24 or len(email) > 254 or len(description) > 4000
    ):
        return HTMLResponse(
            content=render_register_gym_page(user, error="Одно из полей заявки превышает допустимую длину."),
            status_code=400,
        )
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return HTMLResponse(
            content=render_register_gym_page(user, error="Проверьте адрес электронной почты."),
            status_code=400,
        )

    if settings.YANDEX_MAPS_API_KEY:
        if latitude is None or longitude is None or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return HTMLResponse(
                content=render_register_gym_page(
                    user, error="Выберите адрес из подсказок, чтобы мы могли определить точное расположение зала."
                ),
                status_code=400,
            )

    application = SportOrderRequest(
        applicant_id=user.id,
        application={"name": name, "city": city, "address": address, "phone": normalized_phone,
                     "email": email, "description": description},
    )
    db.add(application)
    add_consents(db, versions=[(ConsentDocument.PD_CONSENT, LEGAL_VERSION)],
                 source="sport_business_apply", user_id=user.id, phone=user.phone, request=request)
    await db.flush()
    request_id = application.id
    await db.commit()
    await notify_admins(db, "Заявка на индивидуальный заказ спортивного клуба",
                        f"Заявка № {request_id}. Согласуйте условия с представителем клуба по почте.")
    return RedirectResponse(f"/sport/business?submitted={request_id}", status_code=303)
