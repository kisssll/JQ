"""Пилот внешних карточек каталога."""

import sqlalchemy as sa
from alembic import op

revision = "d3c42ca21f63"
down_revision = "a6e390e2c18b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "external_cards",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("vk_id", sa.BigInteger, nullable=False),
        sa.Column("source_url", sa.String(160), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("city", sa.String(100), nullable=False),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("announced_on", sa.Date, nullable=False),
        sa.Column("description", sa.String(420), nullable=False),
        sa.Column("synthetic", sa.Boolean, nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="draft"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("salon_id", sa.Integer, sa.ForeignKey("salons.id", ondelete="SET NULL"), unique=True),
        sa.UniqueConstraint("kind", "vk_id", name="uq_external_card_source"),
        sa.CheckConstraint("kind IN ('person','organization') AND vk_id > 0", name="ck_external_card_source"),
        sa.CheckConstraint("status IN ('draft','published','skipped','hidden','removed')",
                           name="ck_external_card_status"),
    )
    op.create_index("ix_external_cards_catalog", "external_cards", ["city", "category"],
                    postgresql_where=sa.text("status = 'published'"))
    op.create_table(
        "external_card_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("card_id", sa.Integer, sa.ForeignKey("external_cards.id"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("basis", sa.Text, nullable=False),
        sa.Column("decision", sa.String(8)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('claim','removal')", name="ck_external_request_kind"),
        sa.CheckConstraint("decision IN ('approved','rejected')", name="ck_external_request_decision"),
    )
    op.create_index("ix_external_card_requests_card_id", "external_card_requests", ["card_id"])
    op.create_index("ix_external_request_open", "external_card_requests", ["card_id", "user_id", "kind"],
                    unique=True, postgresql_where=sa.text("decision IS NULL"))
    op.create_table(
        "external_card_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("card_id", sa.Integer, sa.ForeignKey("external_cards.id"), nullable=False),
        sa.Column("actor_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("basis", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_external_event_card_version", "external_card_events", ["card_id", "version"])
    op.create_table(
        "external_bot_cursors",
        sa.Column("bot_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("offset", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "external_bot_deliveries",
        sa.Column("bot_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("chat_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("state", sa.String(12), nullable=False),
    )
    op.create_table(
        "external_bot_desks",
        sa.Column("actor_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("card_id", sa.Integer, sa.ForeignKey("external_cards.id"), nullable=False),
    )


def downgrade():
    op.drop_table("external_bot_desks")
    op.drop_table("external_bot_deliveries")
    op.drop_table("external_bot_cursors")
    op.drop_table("external_card_events")
    op.drop_table("external_card_requests")
    op.drop_table("external_cards")
