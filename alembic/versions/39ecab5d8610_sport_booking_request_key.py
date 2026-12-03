"""Make repeated submission of a sport booking idempotent."""

import sqlalchemy as sa
from alembic import op

revision = "39ecab5d8610"
down_revision = "2c8ac6d71e94"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_bookings", sa.Column("request_key", sa.String(36)))
    op.create_unique_constraint("uq_sport_booking_request_key", "sport_bookings", ["organization_id", "request_key"])


def downgrade():
    op.drop_column("sport_bookings", "request_key")
