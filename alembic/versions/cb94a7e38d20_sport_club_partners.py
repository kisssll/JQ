"""Store partners shown on the Sparta club website."""

import sqlalchemy as sa
from alembic import op

revision = "cb94a7e38d20"
down_revision = "a6e390e2c18b"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_organizations", sa.Column("partners", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("sport_organizations", "partners")
