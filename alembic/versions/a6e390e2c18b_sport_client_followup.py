"""Store the next contact for a club participant."""

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "a6e390e2c18b"
down_revision = "f51c83d42e76"
branch_labels = None
depends_on = None


def upgrade():
    if os.getenv("ENVIRONMENT") == "production" and os.getenv("PROD_BACKUP_VERIFIED") != "1":
        raise RuntimeError("Run deploy.sh prod with a verified PostgreSQL backup before adding CRM follow-ups.")
    op.add_column("sport_participants", sa.Column("followup", JSONB(), nullable=True))


def downgrade():
    op.drop_column("sport_participants", "followup")
