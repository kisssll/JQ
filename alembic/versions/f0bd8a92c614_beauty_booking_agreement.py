"""Подтверждения оферты и поручения для записи в пробном периоде."""

import sqlalchemy as sa
from alembic import op

revision = "f0bd8a92c614"
down_revision = "d3b85c4f210a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("salons", sa.Column("booking_agreement", sa.JSON()))


def downgrade():
    op.drop_column("salons", "booking_agreement")
