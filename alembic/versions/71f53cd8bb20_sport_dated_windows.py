"""Add dated individual coaching windows."""

import sqlalchemy as sa
from alembic import op

revision = "71f53cd8bb20"
down_revision = "58ce127da06a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_coach_notifications", sa.Column("client_only", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("sport_coach_schedules", sa.Column("window_date", sa.Date()))
    op.add_column("sport_coach_schedules", sa.Column("service_id", sa.Integer()))
    op.add_column("sport_coach_schedules", sa.Column("venue_id", sa.Integer()))
    op.create_foreign_key("fk_sport_window_service", "sport_coach_schedules", "sport_services", ["service_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_sport_window_venue", "sport_coach_schedules", "sport_venues", ["venue_id"], ["id"], ondelete="SET NULL")


def downgrade():
    op.drop_column("sport_coach_notifications", "client_only")
    op.execute("DELETE FROM sport_coach_schedules WHERE window_date IS NOT NULL")
    for name in ("venue_id", "service_id", "window_date"):
        op.drop_column("sport_coach_schedules", name)
