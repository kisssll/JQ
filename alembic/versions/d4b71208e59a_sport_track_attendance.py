"""Allow each sports club to turn off attendance tracking."""

import sqlalchemy as sa
from alembic import op

revision = "d4b71208e59a"
down_revision = "f807be39a45d"
branch_labels = None
depends_on = None


def upgrade():
    columns = sa.inspect(op.get_bind()).get_columns("sport_organizations")
    if not any(column["name"] == "track_attendance" for column in columns):
        op.add_column("sport_organizations", sa.Column("track_attendance", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    payment_columns = sa.inspect(op.get_bind()).get_columns("sport_payments")
    # The retired production branch already owned this column.
    if not any(column["name"] == "access_scope" for column in payment_columns):
        op.drop_column("sport_organizations", "track_attendance")
