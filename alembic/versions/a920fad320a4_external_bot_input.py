"""Состояние ввода для модерации каталога в Telegram."""

import sqlalchemy as sa
from alembic import op

revision = "a920fad320a4"
down_revision = "d3c42ca21f63"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "external_bot_inputs",
        sa.Column("actor_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("card_id", sa.Integer, sa.ForeignKey("external_cards.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("nonce", sa.String(24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ticket_id", sa.Integer, sa.ForeignKey("external_card_requests.id")),
        sa.Column("prompt_message_id", sa.BigInteger),
        sa.Column("card_message_id", sa.BigInteger),
    )


def downgrade():
    op.drop_table("external_bot_inputs")
