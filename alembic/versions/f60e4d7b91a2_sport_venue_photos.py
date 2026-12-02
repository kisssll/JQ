"""Store ordered photo galleries for individual sports venues."""

import sqlalchemy as sa
from alembic import op

revision = "f60e4d7b91a2"
down_revision = "f32bc590d784"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_venues", sa.Column("photo_urls", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("sport_venues", "photo_urls")
