"""Retain booking visit and payment correction history."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "fb2a3809cd61"
down_revision = "f816a4c21d75"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_bookings", sa.Column("had_visit", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("UPDATE sport_bookings SET had_visit = true WHERE status = 'came'")
    op.create_table("sport_booking_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("booking_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))


def downgrade():
    op.drop_table("sport_booking_events")
    op.drop_column("sport_bookings", "had_visit")
