"""Данные пилота внешних карточек и общая история решений."""

from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.models import Base


class ExternalCard(Base):
    __tablename__ = "external_cards"
    __table_args__ = (
        UniqueConstraint("vk_kind", "vk_id", name="uq_external_card_source"),
        CheckConstraint("kind IN ('person','organization') AND vk_id > 0", name="ck_external_card_source"),
        CheckConstraint("vk_kind IN ('personal','community') AND (kind <> 'organization' OR vk_kind = 'community')",
                        name="ck_external_card_vk_kind"),
        CheckConstraint("status IN ('draft','published','skipped','hidden','removed')", name="ck_external_card_status"),
        Index("ix_external_cards_catalog", "city", "category", postgresql_where=text("status = 'published'")),
        Index("ix_external_cards_lead_review", "lead_finder_touched", "announced_on", "id",
              postgresql_where=text("lead_finder_review AND status = 'draft'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))
    vk_id: Mapped[int] = mapped_column(BigInteger)
    vk_kind: Mapped[str] = mapped_column(String(9))
    source_url: Mapped[str] = mapped_column(String(160))
    name: Mapped[str] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(40))
    announced_on: Mapped[date]
    description: Mapped[str] = mapped_column(String(420))
    synthetic: Mapped[bool]
    lead_finder_review: Mapped[bool] = mapped_column(server_default=text("false"))
    lead_finder_touched: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(String(12), server_default="draft")
    version: Mapped[int] = mapped_column(server_default="1")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    salon_id: Mapped[int | None] = mapped_column(ForeignKey("salons.id", ondelete="SET NULL"), unique=True)


class ExternalRequest(Base):
    __tablename__ = "external_card_requests"
    __table_args__ = (
        CheckConstraint("kind IN ('claim','removal')", name="ck_external_request_kind"),
        CheckConstraint("decision IN ('approved','rejected')", name="ck_external_request_decision"),
        Index("ix_external_request_open", "card_id", "user_id", "kind", unique=True,
              postgresql_where=text("decision IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(8))
    basis: Mapped[str] = mapped_column(Text)
    decision: Mapped[str | None] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExternalEvent(Base):
    __tablename__ = "external_card_events"
    __table_args__ = (Index("ix_external_event_card_version", "card_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int]
    action: Mapped[str] = mapped_column(String(32))
    channel: Mapped[str] = mapped_column(String(12))
    basis: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExternalBotCursor(Base):
    __tablename__ = "external_bot_cursors"

    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    offset: Mapped[int] = mapped_column(BigInteger)


class ExternalBotDelivery(Base):
    __tablename__ = "external_bot_deliveries"

    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    day: Mapped[date] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(String(12))


class ExternalBotDesk(Base):
    __tablename__ = "external_bot_desks"

    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id"))


class ExternalBotInput(Base):
    """Текущий ввод модератора, привязанный к версии карточки и сообщению."""

    __tablename__ = "external_bot_inputs"

    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id"))
    version: Mapped[int]
    kind: Mapped[str] = mapped_column(String(24))
    nonce: Mapped[str] = mapped_column(String(24))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("external_card_requests.id"))
    prompt_message_id: Mapped[int | None] = mapped_column(BigInteger)
    card_message_id: Mapped[int | None] = mapped_column(BigInteger)


class ExternalCardPhoto(Base):
    __tablename__ = "external_card_photos"
    __table_args__ = (
        CheckConstraint("origin IN ('cover','avatar','manual','removed') AND (jpeg IS NULL) = (origin = 'removed')",
                        name="ck_external_card_photo_origin"),
    )

    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id", ondelete="CASCADE"), primary_key=True)
    origin: Mapped[str] = mapped_column(String(8))
    jpeg: Mapped[bytes | None] = mapped_column(LargeBinary)


EXTERNAL_GALLERY_STATE = (
    "(state = 'removed' AND jpeg IS NULL AND vk_image_url IS NULL AND vk_target_url IS NULL) OR "
    "(state IN ('candidate','approved') AND ((jpeg IS NOT NULL AND vk_image_url IS NULL "
    "AND vk_target_url IS NULL) OR (jpeg IS NULL AND vk_image_url IS NOT NULL AND vk_target_url IS NOT NULL)))"
)


class ExternalGalleryPhoto(Base):
    __tablename__ = "external_gallery_photos"
    __table_args__ = (
        UniqueConstraint("card_id", "source_url", "position", name="uq_external_gallery_position"),
        CheckConstraint("position BETWEEN 1 AND 8", name="ck_external_gallery_position"),
        CheckConstraint(EXTERNAL_GALLERY_STATE,
                        name="ck_external_gallery_state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id", ondelete="CASCADE"))
    source_url: Mapped[str] = mapped_column(String(160))
    position: Mapped[int]
    state: Mapped[str] = mapped_column(String(9))
    jpeg: Mapped[bytes | None] = mapped_column(LargeBinary)

    vk_image_url: Mapped[str | None] = mapped_column(Text)
    vk_target_url: Mapped[str | None] = mapped_column(String(160))


class ExternalOperatorReview(Base):
    """Пачка и результат сохраняются независимо от даты и перезапуска бота."""

    __tablename__ = "external_operator_reviews"
    __table_args__ = (
        UniqueConstraint("actor_id", "batch", "position", name="uq_external_operator_batch_position"),
        CheckConstraint("batch > 0 AND position BETWEEN 1 AND 50", name="ck_external_operator_position"),
        CheckConstraint("state IN ('review','notify','notified','skipped','closed')",
                        name="ck_external_operator_state"),
    )

    card_id: Mapped[int] = mapped_column(ForeignKey("external_cards.id", ondelete="CASCADE"), primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    batch: Mapped[int]
    position: Mapped[int]
    state: Mapped[str] = mapped_column(String(8), server_default="review")
