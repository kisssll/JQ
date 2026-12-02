"""Organization panel defaults."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "e4f39c621abd"
down_revision = "d87c621a49be"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_organizations", sa.Column("panel_settings", JSONB(), nullable=True))


def downgrade():
    op.drop_column("sport_organizations", "panel_settings")
