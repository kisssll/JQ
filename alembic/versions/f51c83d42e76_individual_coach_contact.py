"""Allow coach contact sharing for a booked individual session."""
from alembic import op
import sqlalchemy as sa

revision = "f51c83d42e76"
down_revision = "fb2a3809cd61"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_coaches", sa.Column("individual_contact", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("sport_coaches", "individual_contact")
