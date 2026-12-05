"""Архив салона по решению создателя."""

import sqlalchemy as sa
from alembic import op

revision = "a6c21db8e409"
down_revision = "bd409ea37c21"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("salons", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("salons", "archived_at")
