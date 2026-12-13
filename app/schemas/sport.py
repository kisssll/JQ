from datetime import date, datetime, time
from typing import Literal, Optional
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, field_validator, model_validator
from app.core.config import settings
from app.web.pages.legal import LEGAL_VERSION


MenuSection = Literal["overview", "bookings", "payments", "promotions", "clients", "visits", "schedule", "individual", "team", "settings", "panel", "reports", "reviews"]


class SportPanelSettings(BaseModel):
    order: list[MenuSection] = Field(default_factory=list, max_length=13)
    hidden: list[MenuSection] = Field(default_factory=list, max_length=13)
    trials: Literal["new", "unscheduled", "all"] = "new"
    payments: Literal["all", "paid", "pending", "review", "outstanding", "received"] = "review"
    clients: Literal["active", "trial"] = "active"

    @field_validator("order", "hidden")
    @classmethod
    def unique_sections(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Разделы не должны повторяться")
        return value

    @field_validator("hidden")
    @classmethod
    def keep_core_sections_visible(cls, value: list[MenuSection]) -> list[MenuSection]:
        if {"overview", "bookings", "schedule", "settings", "panel"}.intersection(value):
            raise ValueError("Основные разделы панели нельзя скрыть")
        return value


class SportPanelMenuUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order: list[str] = Field(max_length=100)
    hidden: list[str] = Field(max_length=100)

    @field_validator("order", "hidden")
    @classmethod
    def unique_menu_values(cls, value: list[str]) -> list[str]:
        if any(not item or item.strip() != item or len(item) > 64 for item in value):
            raise ValueError("Некорректный пункт меню")
        if len(set(value)) != len(value):
            raise ValueError("Разделы не должны повторяться")
        return value

    @field_validator("hidden")
    @classmethod
    def keep_core_sections_visible(cls, value: list[str]) -> list[str]:
        if {"overview", "bookings", "schedule", "settings", "panel"}.intersection(value):
            raise ValueError("Основные разделы панели нельзя скрыть")
        return value


class SportPartner(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    website_url: HttpUrl
    logo_url: str = Field(min_length=1, max_length=500)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("logo_url")
    @classmethod
    def validate_logo(cls, value: str) -> str:
        url = _image_url(value)
        if not url:
            raise ValueError("Укажите логотип партнёра")
        return url


class SportOrganizationResponse(BaseModel):
    slug: str
    name: str
    city: str
    description: str
    logo_url: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    cover_url: Optional[str] = None
    allow_time_requests: bool = True
    panel_settings: SportPanelSettings | None = None
    partners: list[SportPartner] | None = None
    track_attendance: bool = True
    vk_url: Optional[str] = None
    telegram_url: Optional[str] = None


class SportTrainingResponse(BaseModel):
    id: str
    days: list[int]
    time: str
    end: str
    coach: str
    gym: str
    discipline: str
    active: bool
    color: str = "red"
    acceptsTrials: bool = True


class SportScheduleResponse(BaseModel):
    organization: SportOrganizationResponse
    trainings: list[SportTrainingResponse]
    exceptions: dict[str, bool]


class SportTrainingUpdate(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    days: list[int] = Field(min_length=1, max_length=7)
    time: time
    end: time
    coach: str = Field(min_length=1, max_length=160)
    coachId: int | None = Field(default=None, ge=1)
    gym: str = Field(min_length=1, max_length=200)
    discipline: str = Field(min_length=1, max_length=120)
    active: bool
    acceptsTrials: Optional[bool] = None
    color: str = Field(default="red", pattern=r"^(red|#[0-9a-fA-F]{6})$")

    @field_validator("days")
    @classmethod
    def _valid_days(cls, value: list[int]) -> list[int]:
        if any(day < 0 or day > 6 for day in value) or len(set(value)) != len(value):
            raise ValueError("Дни недели должны быть уникальными числами от 0 до 6")
        return value

    @field_validator("coach", "gym", "discipline", mode="before")
    @classmethod
    def _trim_schedule_text(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_time_range(self):
        if self.end <= self.time:
            raise ValueError("Время окончания должно быть позже времени начала")
        return self


class SportScheduleUpdate(BaseModel):
    trainings: list[SportTrainingUpdate] = Field(max_length=500)
    exceptions: dict[str, bool] = Field(default_factory=dict)


class SportBookingCreate(BaseModel):
    single_visit: bool = False
    request_key: UUID | None = None
    participant_id: Optional[int] = Field(default=None, ge=1)
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=10, max_length=24)
    email: Optional[EmailStr] = None
    experience: Optional[str] = Field(default=None, max_length=80)
    plan_code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    kind: Literal["Пробное", "Обычное"]
    participant: Literal["self", "child"]
    child_name: Optional[str] = Field(default=None, max_length=100)
    child_age: Optional[int] = Field(default=None, ge=5, le=17)
    training_id: Optional[str] = Field(default=None, max_length=64)
    booking_date: Optional[date] = None
    gym: str = Field(min_length=2, max_length=200)
    discipline: str = Field(min_length=2, max_length=120)
    pd_consent: bool
    statement_consent: bool = False
    statement_version: Optional[str] = Field(default=None, max_length=64)
    consent_version: str = Field(min_length=1, max_length=32)

    @field_validator("name", "gym", "discipline", mode="before")
    @classmethod
    def _trim_required_text(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @field_validator("phone", mode="before")
    @classmethod
    def _trim_phone(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @field_validator("email", mode="before")
    @classmethod
    def _trim_email(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() or None if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_participant(self):
        if self.participant == "child" and (not self.child_name or self.child_age is None):
            raise ValueError("Для записи ребёнка укажите имя и возраст")
        if self.participant == "self" and (self.child_name or self.child_age is not None):
            raise ValueError("Данные ребёнка допустимы только при записи ребёнка")
        if (self.training_id is None) != (self.booking_date is None):
            raise ValueError("Для записи на тренировку выберите и дату, и занятие")
        if not self.pd_consent:
            raise ValueError("Необходимо согласие на обработку персональных данных")
        return self


def _image_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if value.startswith(("/uploads/", "/photos/", "/static/")) and "\\" not in value:
        return value
    HttpUrl(value)
    return value


class SportProfileUpdate(BaseModel):
    panel_settings: SportPanelSettings | None = None
    partners: list[SportPartner] | None = Field(default=None, max_length=20)
    allow_time_requests: Optional[bool] = None
    track_attendance: Optional[bool] = None
    name: Optional[str] = Field(default=None, min_length=2, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    address: Optional[str] = Field(default=None, max_length=300)
    phone: Optional[str] = Field(default=None, max_length=24)
    email: Optional[EmailStr] = None
    logo_url: Optional[str] = Field(default=None, max_length=500)
    cover_url: Optional[str] = Field(default=None, max_length=500)
    vk_url: Optional[HttpUrl] = None
    telegram_url: Optional[HttpUrl] = None

    _validate_images = field_validator("logo_url", "cover_url")(_image_url)

    @field_validator("vk_url", "telegram_url")
    @classmethod
    def validate_social_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is not None and len(str(value)) > 500:
            raise ValueError("Ссылка должна быть не длиннее 500 символов")
        return value


def _site_title(value: str) -> str:
    if not value.strip():
        raise ValueError("Заполните обязательное поле")
    return value.strip()


class SportProrationBand(BaseModel):
    start: int = Field(ge=1, le=31)
    end: int = Field(ge=1, le=31)
    numerator: int = Field(ge=0, le=10000)
    denominator: int = Field(ge=1, le=10000)


class SportMembershipCheckout(BaseModel):
    start_date: date | None = None
    promo_code: str = Field("", max_length=64)
    coach_id: int | None = Field(None, ge=1)
    venue_id: int | None = Field(None, ge=1)
    lessons: int | None = Field(default=None, ge=1, le=1000)
    request_key: UUID | None = None
    participant_id: int = Field(ge=1)
    plan_code: str = Field(min_length=1, max_length=64)
    billing_period: Literal["current", "current_and_next"] | None = None
    refresh_payment_id: int | None = Field(default=None, ge=1)
    expected: dict


class SportParticipantInput(BaseModel):
    height_cm: float | None = Field(None, gt=0, le=300)
    weight_kg: float | None = Field(None, gt=0, le=600)
    kind: Literal["self", "child"] = "child"
    name: str = Field(min_length=2, max_length=100)
    age: int | None = Field(default=None, ge=5, le=120)
    request_key: UUID | None = None

    @model_validator(mode="after")
    def check_age(self):
        if self.age is not None and (self.kind == "child" and self.age > 17 or self.kind == "self" and self.age < 18):
            raise ValueError("Проверьте возраст спортсмена")
        return self


class SportClientFollowupInput(BaseModel):
    next_on: date | None = None
    responsible: str = Field("", max_length=100)
    outcome: str = Field("", max_length=1000)


class SportClientProfileUpdate(SportParticipantInput):
    representative: str | None = Field(default=None, max_length=100)


class SportManualClientInput(SportParticipantInput):
    phone: str = Field(max_length=32)
    representative: str = Field(default="", max_length=100)


class SportProrationSettings(BaseModel):
    proration_method: Literal["daily", "weekly"] | None = None
    custom_proration: bool = False
    include_next_month: bool = False
    proration_start_day: int = Field(default=11, ge=2, le=31)
    proration_bands: list[SportProrationBand] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def validate_proration(self):
        if self.include_next_month and self.proration_method is None:
            raise ValueError("Для объединённой оплаты выберите способ перерасчёта")
        if self.proration_method == "weekly":
            expected = self.proration_start_day
            for band in sorted(self.proration_bands, key=lambda item: item.start):
                if band.start != expected or band.end < band.start or band.numerator > band.denominator:
                    raise ValueError("Диапазоны должны идти подряд, а доли должны быть от 0 до 1")
                expected = band.end + 1
            if expected != 32:
                raise ValueError("Диапазоны должны покрывать все дни перерасчёта до 31-го включительно")
        return self


class SportProrationPreview(SportProrationSettings):
    month: date
    price: int = Field(ge=0, le=100_000_000)
    due_day: int | None = Field(default=None, ge=1, le=28)
    billing_period: Literal["current", "current_and_next"] | None = None


class SportPaymentSettings(SportProrationSettings):
    method: Literal["club", "qr", "link"] = "club"
    methods: list[Literal["cash", "qr", "card", "link", "transfer"]] | None = None
    qr_url: Optional[str] = Field(default=None, max_length=500)
    payment_url: Optional[HttpUrl] = None
    transfer_recipient: str | None = Field(default=None, max_length=180)
    transfer_details: str | None = Field(default=None, max_length=1600)
    due_day: Optional[int] = Field(default=None, ge=1, le=28)
    timezone: str = Field(default_factory=lambda: settings.DEFAULT_TIMEZONE, max_length=64)

    _validate_qr = field_validator("qr_url")(_image_url)

    @model_validator(mode="after")
    def validate_settings(self):
        if self.methods is not None:
            if not self.methods or len(self.methods) != len(set(self.methods)):
                raise ValueError("Выберите хотя бы один способ оплаты без повторов")
            if "qr" in self.methods and not self.qr_url:
                raise ValueError("Загрузите QR клуба")
            if "link" in self.methods and not self.payment_url:
                raise ValueError("Добавьте ссылку на оплату")
            if "transfer" in self.methods and not ((self.transfer_recipient or "").strip() and (self.transfer_details or "").strip()):
                raise ValueError("Укажите получателя и реквизиты для перевода")
        if self.methods is None and self.method == "qr" and not self.qr_url:
            raise ValueError("Добавьте QR клуба")
        if self.methods is None and self.method == "link" and not self.payment_url:
            raise ValueError("Добавьте ссылку на оплату")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Укажите часовой пояс клуба") from exc
        return self


class SportVenueCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    address: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=2000)
    hours: str = Field(default="", max_length=160)
    photo_url: Optional[str] = Field(default=None, max_length=500)

    _validate_image = field_validator("photo_url")(_image_url)
    _validate_title = field_validator("name", "address")(_site_title)


class SportVenuePhotosUpdate(BaseModel):
    photos: list[str] = Field(max_length=10)
    expected: list[str] = Field(max_length=10)

    @field_validator("photos")
    @classmethod
    def validate_photos(cls, values: list[str]) -> list[str]:
        urls = []
        for value in values:
            url = _image_url(value)
            if not url or len(url) > 500:
                raise ValueError("Укажите действительный адрес фотографии")
            urls.append(url)
        if len(set(urls)) != len(urls):
            raise ValueError("Фотографии не должны повторяться")
        return urls


class SportDisciplineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    level: str = Field(default="", max_length=120)
    photo_url: Optional[str] = Field(default=None, max_length=500)

    _validate_image = field_validator("photo_url")(_image_url)
    _validate_title = field_validator("name")(_site_title)


class SportPlanCheckoutSettings(BaseModel):
    assignment: bool
    choose_start_date: bool = False
    coaches: list[int] = Field(default_factory=list, max_length=200)
    venues: list[int] = Field(default_factory=list, max_length=200)
    variants: list[int] = Field(default_factory=list, max_length=100)
    base_lessons: int = Field(default=12, ge=1, le=1000)
    duration_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("variants")
    @classmethod
    def valid_variants(cls, value: list[int]) -> list[int]:
        if any(not 1 <= count <= 1000 for count in value) or len(set(value)) != len(value):
            raise ValueError("Укажите уникальные числа занятий от 1 до 1000")
        return value


class SportPlanCreate(BaseModel):
    is_active: bool = True
    checkout_settings: SportPlanCheckoutSettings | None = None
    service_ids: list[int] = Field(default_factory=list, max_length=200)
    booking_kind: Literal["group", "individual", "trial"] | None = None
    monthly: Optional[bool] = None
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    price: int = Field(ge=0)
    unit: str = Field(default="", max_length=80)
    items: list[str] = Field(default_factory=list)
    featured: bool = False

    _validate_title = field_validator("code", "name")(_site_title)


class SportGalleryCreate(BaseModel):
    image_url: str = Field(min_length=1, max_length=500)
    alt_text: str = Field(default="", max_length=200)
    caption: str = Field(default="", max_length=200)
    sort_order: int = Field(default=0, ge=0, le=2147483647)

    @field_validator("image_url")
    @classmethod
    def validate_image(cls, value: str) -> str:
        if not (url := _image_url(value)):
            raise ValueError("Укажите фотографию")
        return url


class SportCoachScheduleItem(BaseModel):
    day_of_week: int = Field(ge=0, le=6)  # 0=Mon ... 6=Sun
    start_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    end_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    slot_duration_minutes: int = Field(default=60, ge=15, le=240)
    break_minutes: int = Field(default=15, ge=0, le=120)

    @model_validator(mode="after")
    def validate_interval(self):
        if time.fromisoformat(self.start_time) >= time.fromisoformat(self.end_time):
            raise ValueError("Окончание окна должно быть позже начала")
        return self


class SportDatedCoachWindow(BaseModel):
    day: date
    start_time: time
    end_time: time
    service_id: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    venue_id: int | None = Field(default=None, ge=1)


class SportDatedWindowName(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class SportCoachScheduleUpdate(BaseModel):
    schedules: list[SportCoachScheduleItem] = Field(max_length=84)


class SportServiceCreate(BaseModel):
    coach_id: Optional[int] = None
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    price: int = Field(ge=0)
    duration_minutes: int = Field(default=60, ge=15, le=240)


class SportCoachBookingCreate(BaseModel):
    participant_id: int | None = Field(default=None, ge=1)
    request_key: UUID | None = None
    plan_code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    statement_consent: bool = False
    statement_version: Optional[str] = Field(default=None, max_length=64)
    coach_id: int
    service_id: int
    start_time: datetime
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=6, max_length=24)
    email: Optional[EmailStr] = None
    consent_version: str = Field(default=LEGAL_VERSION)
    pd_consent: bool = True


class SportStaffInvite(BaseModel):
    phone: str = Field(min_length=6, max_length=24)
    full_name: str = Field(min_length=2, max_length=100)
    role: Literal["owner", "manager", "admin", "trainer"] = "admin"
    permissions: dict[str, bool] = Field(default_factory=dict)


class SportScheduleClosureCreate(BaseModel):
    coach_id: Optional[int] = None
    venue_id: Optional[int] = None
    date: date
    date_to: Optional[date] = None
    reason: str = Field(default="", max_length=255)


class SportBookingReschedule(BaseModel):
    new_start_time: datetime


class SportReviewCreate(BaseModel):
    coach_id: Optional[int] = None
    booking_id: Optional[int] = None
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)


class SportReviewReply(BaseModel):
    admin_response: str = Field(min_length=1, max_length=2000)


class SportCoachPayrollUpdate(BaseModel):
    commission_percent: int = Field(default=50, ge=0, le=100)
    base_rate_per_session: int = Field(default=0, ge=0)
    bonus: int = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=255)

