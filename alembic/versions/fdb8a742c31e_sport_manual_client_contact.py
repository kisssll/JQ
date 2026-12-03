"""Store the representative supplied when a club enters a client manually."""

import sqlalchemy as sa
from alembic import op

revision = "fdb8a742c31e"
down_revision = "d4b71208e59a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_participants", sa.Column("manual_contact_name", sa.String(length=100), nullable=True))


def downgrade():
    op.drop_column("sport_participants", "manual_contact_name")
