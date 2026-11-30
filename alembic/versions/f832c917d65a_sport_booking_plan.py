"""Preserve the selected tariff on sport bookings."""

import sqlalchemy as sa
from alembic import op

revision = "f832c917d65a"
down_revision = "f24d81b30ae6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_bookings", sa.Column("selected_plan", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("sport_bookings", "selected_plan")
