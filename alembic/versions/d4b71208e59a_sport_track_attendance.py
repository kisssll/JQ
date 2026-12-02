"""Allow each sports club to turn off attendance tracking."""

import sqlalchemy as sa
from alembic import op

revision = "d4b71208e59a"
down_revision = "f807be39a45d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_organizations", sa.Column("track_attendance", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column("sport_organizations", "track_attendance")
