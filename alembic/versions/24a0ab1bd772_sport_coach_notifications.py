"""Add durable coaching notifications for sports bookings."""

import sqlalchemy as sa
from alembic import op

revision = "24a0ab1bd772"
down_revision = "1d047ecc5ab9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sport_coach_notifications",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organization_id", sa.Integer, sa.ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("coach_id", sa.Integer, sa.ForeignKey("sport_coaches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("booking_id", sa.Integer, sa.ForeignKey("sport_bookings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(24), nullable=False),
        sa.Column("class_date", sa.Date, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for key in ("organization_id", "coach_id", "queued_at"):
        op.create_index(f"ix_sport_coach_notifications_{key}", "sport_coach_notifications", [key])


def downgrade():
    op.drop_table("sport_coach_notifications")
