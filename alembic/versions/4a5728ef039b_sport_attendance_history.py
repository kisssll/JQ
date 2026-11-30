"""Keep cancellation reasons and the coach who conducted each visit."""

import sqlalchemy as sa
from alembic import op

revision = "4a5728ef039b"
down_revision = "39ecab5d8610"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_bookings", sa.Column("cancellation_reason", sa.String(255)))
    op.add_column("sport_bookings", sa.Column("attendance_coach_id", sa.Integer))
    op.create_foreign_key("fk_sport_attendance_coach", "sport_bookings", "sport_coaches",
                          ["attendance_coach_id"], ["id"], ondelete="SET NULL")
    op.execute("""
        UPDATE sport_bookings AS booking SET attendance_coach_id = training.coach_id
        FROM sport_trainings AS training
        WHERE booking.training_id = training.id AND booking.status = 'came'
    """)


def downgrade():
    op.drop_column("sport_bookings", "attendance_coach_id")
    op.drop_column("sport_bookings", "cancellation_reason")
