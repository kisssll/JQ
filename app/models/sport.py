from datetime import date, datetime, time
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.models import Base


class SportOrderRequest(Base):
    """Заявка на согласование и сохранённая копия подтверждённых условий."""
    __tablename__ = "sport_order_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    applicant_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    application: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    organization_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="SET NULL"),
    )
    order: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True))
    recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class SportOrganization(Base):
    __tablename__ = "sport_organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    individual_order: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    @classmethod
    def order_access(cls):
        """Старые клубы продолжают работать по прежним условиям."""
        active = select(SportOrderRequest.id).where(
            SportOrderRequest.organization_id == cls.id,
            SportOrderRequest.starts_at <= func.now(), SportOrderRequest.ends_at > func.now(),
        ).exists()
        return cls.individual_order.is_(False) | active

    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    logo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    cover_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    allow_time_requests: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    track_attendance: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    panel_settings: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True))
    payment_settings: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    site_documents: Mapped[Optional[list[dict]]] = mapped_column(JSON, nullable=True)
    partners: Mapped[Optional[list[dict]]] = mapped_column(JSON, nullable=True)
    training_agreements: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    vk_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    telegram_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)
    creator_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    moderation_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="approved", server_default="approved"
    )
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    subscription_tier: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, default="gym", server_default="gym")
    subscription_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="trialing", server_default="trialing"
    )
    subscription_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    custom_subscription_price: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    custom_subscription_notes: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


SPORT_PERMISSION_KEYS = (
    "edit_site",          # публичный сайт клуба
    "manage_panel_preferences",  # порядок и видимость меню панели
    "manage_owners",      # передача владения, назначение совладельцев
    "manage_managers",    # назначение управляющих
    "manage_admins",      # назначение администраторов
    "manage_coaches",     # найм тренеров, услуги, графики
    "manage_schedule",    # расписание групповых и персональных тренировок
    "manage_bookings",    # подтверждение, отмена, отметка посещения / неявки
    "manage_promotions",
    "manage_reviews",     # ответы на отзывы
    "issue_memberships",  # создание абонементов и заявок на оплату
    "confirm_payments",   # подтверждение фактических поступлений
    "view_finances",      # отчёты о выручке, аналитика
    "manage_payroll",     # ставки тренеров, расчёт зарплат
)

SPORT_OWNER_PERMISSIONS: dict[str, bool] = {k: True for k in SPORT_PERMISSION_KEYS}
SPORT_MANAGER_PERMISSIONS: dict[str, bool] = {
    **SPORT_OWNER_PERMISSIONS,
    "manage_promotions": False,
    "manage_owners": False,
    "edit_site": False,
    "manage_panel_preferences": False,
}
SPORT_ADMIN_PERMISSIONS: dict[str, bool] = {
    **SPORT_OWNER_PERMISSIONS,
    "manage_promotions": False,
    "manage_owners": False,
    "manage_managers": False,
    "edit_site": False,
    "issue_memberships": False,
    "confirm_payments": False,
    "view_finances": False,
    "manage_payroll": False,
    "manage_panel_preferences": True,
}


class SportGymMember(Base):
    __tablename__ = "sport_gym_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_sport_gym_member"),
        CheckConstraint("role IN ('owner', 'manager', 'admin')", name="ck_sport_gym_member_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    photo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    permissions: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    is_creator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SportScheduleClosure(Base):
    """Закрытые даты (отпуск / больничный тренера либо ремонт / закрытие зала / всего клуба)."""
    __tablename__ = "sport_schedule_closures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    coach_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="CASCADE"), nullable=True, index=True
    )
    venue_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_venues.id", ondelete="CASCADE"), nullable=True, index=True
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SportReview(Base):
    """Отзывы клиентов о клубе и тренерах."""
    __tablename__ = "sport_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    coach_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    booking_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_bookings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rating: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-5
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    admin_response: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SportCoachPayroll(Base):
    """Условия оплаты и расчет вознаграждения тренера."""
    __tablename__ = "sport_coach_payrolls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    coach_id: Mapped[int] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    commission_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=50, server_default="50")
    base_rate_per_session: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    bonus: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    notes: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SportVenue(Base):
    __tablename__ = "sport_venues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    hours: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    photo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    photo_urls: Mapped[Optional[list[str]]] = mapped_column(JSON(none_as_null=True), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class SportCoach(Base):
    individual_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    __tablename__ = "sport_coaches"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_sport_coach_org_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    role: Mapped[str] = mapped_column(String(160), nullable=False, default="Тренер")
    tags: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    experience: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="")
    photo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SportDiscipline(Base):
    __tablename__ = "sport_disciplines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    level: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    photo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class SportMembershipPlan(Base):
    __tablename__ = "sport_membership_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    checkout_settings: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True))
    service_ids: Mapped[list[int]] = mapped_column(JSON, default=list, server_default="[]")
    booking_kind: Mapped[Optional[str]] = mapped_column(String(16))
    monthly: Mapped[Optional[bool]] = mapped_column(Boolean)
    unit: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    items: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    featured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")

    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_sport_membership_plan_org_code"),
        CheckConstraint("price >= 0", name="ck_sport_membership_plan_price"),
    )


class SportGalleryImage(Base):
    __tablename__ = "sport_gallery_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    image_url: Mapped[str] = mapped_column(String(500), nullable=False)
    caption: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    alt_text: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class SportParticipant(Base):
    __tablename__ = "sport_participants"
    __table_args__ = (UniqueConstraint(
        "organization_id", "user_id", "identity_key", name="uq_sport_participant_identity",
    ),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("sport_organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    identity_key: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(100))
    height_cm: Mapped[Optional[float]] = mapped_column(Numeric(5, 1, asdecimal=False))
    weight_kg: Mapped[Optional[float]] = mapped_column(Numeric(5, 1, asdecimal=False))
    manual_contact_name: Mapped[Optional[str]] = mapped_column(String(100))
    followup: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    kind: Mapped[str] = mapped_column(String(12))
    age: Mapped[Optional[int]] = mapped_column(Integer)


class SportClientMembership(Base):
    __tablename__ = "sport_client_memberships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    participant_id: Mapped[int] = mapped_column(ForeignKey("sport_participants.id", ondelete="RESTRICT"), index=True)
    plan_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_membership_plans.id", ondelete="SET NULL"))
    training_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_trainings.id", ondelete="SET NULL"))
    plan_name: Mapped[str] = mapped_column(String(120))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[Optional[date]] = mapped_column(Date)


class SportPromotion(Base):
    __tablename__ = "sport_promotions"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_sport_promotion_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("sport_organizations.id", ondelete="CASCADE"), index=True)
    code: Mapped[Optional[str]] = mapped_column(String(64))
    terms: Mapped[dict] = mapped_column(JSONB)


class SportPayment(Base):
    __tablename__ = "sport_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plan_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_membership_plans.id", ondelete="SET NULL"), nullable=True
    )
    member_name: Mapped[str] = mapped_column(String(160), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(120), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), nullable=False)
    period_parts: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True))
    report_assignment: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True))
    review_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    membership_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_client_memberships.id", ondelete="RESTRICT"), unique=True)
    booking_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_bookings.id", ondelete="SET NULL", name="fk_sport_payment_booking"))
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    valid_until: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    method: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    request_key: Mapped[Optional[str]] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "request_key", name="uq_sport_payment_request_key"),
        UniqueConstraint("booking_id", name="uq_sport_payment_booking"),
        CheckConstraint("amount >= 0", name="ck_sport_payment_amount"),
        CheckConstraint("status IN ('paid', 'pending')", name="ck_sport_payment_status"),
    )


class SportGiftOrder(Base):
    certificate_code: Mapped[str] = mapped_column(String(36), unique=True, server_default=text("gen_random_uuid()::text"))
    __tablename__ = "sport_gift_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("sport_payments.id", ondelete="CASCADE"), unique=True, nullable=False)
    request_key: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    buyer_name: Mapped[str] = mapped_column(String(100), nullable=False)
    buyer_phone: Mapped[str] = mapped_column(String(24), nullable=False)
    giver_name: Mapped[str] = mapped_column(String(100), nullable=False)
    recipient_name: Mapped[str] = mapped_column(String(100), nullable=False)
    anonymous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class SportTraining(Base):
    __tablename__ = "sport_trainings"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_sport_training_org_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    weekdays: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    coach: Mapped[str] = mapped_column(String(160), nullable=False)
    gym: Mapped[str] = mapped_column(String(200), nullable=False)
    discipline: Mapped[str] = mapped_column(String(120), nullable=False)
    accepts_trials: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    color: Mapped[str] = mapped_column(String(7), nullable=False, default="red", server_default="red")
    coach_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    venue_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_venues.id", ondelete="SET NULL"), nullable=True, index=True
    )
    discipline_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_disciplines.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class SportTrainingException(Base):
    __tablename__ = "sport_training_exceptions"
    __table_args__ = (
        UniqueConstraint("training_id", "class_date", name="uq_sport_training_exception_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    training_id: Mapped[int] = mapped_column(
        ForeignKey("sport_trainings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    class_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_cancelled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class SportCoachSchedule(Base):
    """Статичные окна/график тренера по дням недели (0=понедельник ... 6=воскресенье)."""
    __tablename__ = "sport_coach_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    coach_id: Mapped[int] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    window_date: Mapped[Optional[date]] = mapped_column(Date)
    service_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_services.id", ondelete="CASCADE"))
    venue_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_venues.id", ondelete="SET NULL"))
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)  # 0=Mon, 6=Sun
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    slot_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default="60")
    break_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15, server_default="15")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class SportService(Base):
    """Персональные услуги тренеров / клуба (индивидуальная тренировка, консультация и т.д.)."""
    __tablename__ = "sport_services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    coach_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default="60")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class SportBookingEvent(Base):
    __tablename__ = "sport_booking_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("sport_organizations.id", ondelete="CASCADE"))
    booking_id: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SportBooking(Base):
    had_visit: Mapped[bool] = mapped_column(Boolean, server_default="false")
    __tablename__ = "sport_bookings"
    cancelled_by: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    cancellation_reason: Mapped[Optional[str]] = mapped_column(String(255))
    attendance_coach_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_coaches.id", ondelete="SET NULL"))
    selected_plan: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    training_agreement: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    request_key: Mapped[Optional[str]] = mapped_column(String(36))
    __table_args__ = (
        UniqueConstraint("organization_id", "request_key", name="uq_sport_booking_request_key"),
        CheckConstraint(
            "participant IN ('self', 'child')",
            name="ck_sport_booking_participant",
        ),
        Index("ix_sport_bookings_attendance_date", "organization_id", "requested_date",
              postgresql_where=text("status = 'came'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    participant_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sport_participants.id", ondelete="RESTRICT"), index=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("sport_organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    training_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_trainings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    coach_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_coaches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    service_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sport_services.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    contact_name: Mapped[str] = mapped_column(String(100), nullable=False)
    participant: Mapped[str] = mapped_column(String(12), nullable=False)
    child_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    child_age: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)
    experience: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    requested_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    start_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    end_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    price: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    requested_gym: Mapped[str] = mapped_column(String(200), nullable=False)
    requested_discipline: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SportCoachNotification(Base):
    __tablename__ = "sport_coach_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("sport_organizations.id", ondelete="CASCADE"), index=True)
    coach_id: Mapped[int] = mapped_column(ForeignKey("sport_coaches.id", ondelete="CASCADE"), index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("sport_bookings.id", ondelete="CASCADE"))
    client_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    event: Mapped[str] = mapped_column(String(24))
    class_date: Mapped[date] = mapped_column(Date)
    text: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(String(500))
    queued_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
