"""Set booking types, trial availability, and request intake per club."""

import sqlalchemy as sa
from alembic import op

revision = "2c8ac6d71e94"
down_revision = "24a0ab1bd772"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_organizations", sa.Column("allow_time_requests", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("sport_trainings", sa.Column("accepts_trials", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("sport_membership_plans", sa.Column("booking_kind", sa.String(16)))
    op.add_column("sport_membership_plans", sa.Column("monthly", sa.Boolean()))


def downgrade():
    op.drop_column("sport_membership_plans", "monthly")
    op.drop_column("sport_membership_plans", "booking_kind")
    op.drop_column("sport_trainings", "accepts_trials")
    op.drop_column("sport_organizations", "allow_time_requests")
