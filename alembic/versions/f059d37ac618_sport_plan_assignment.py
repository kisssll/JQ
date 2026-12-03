"""Membership plan checkout settings."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f059d37ac618"
down_revision = "e4f39c621abd"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_membership_plans", sa.Column("checkout_settings", JSONB(), nullable=True))


def downgrade():
    op.drop_column("sport_membership_plans", "checkout_settings")
