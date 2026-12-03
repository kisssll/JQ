"""Store the next contact for a club participant."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "a6e390e2c18b"
down_revision = "f51c83d42e76"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_participants", sa.Column("followup", JSONB(), nullable=True))


def downgrade():
    op.drop_column("sport_participants", "followup")
