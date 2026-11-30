"""Store the source of sports booking cancellations."""

import sqlalchemy as sa
from alembic import op

revision = "f95aac72cbde"
down_revision = "f832c917d65a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_bookings", sa.Column("cancelled_by", sa.String(12)))


def downgrade():
    op.drop_column("sport_bookings", "cancelled_by")
