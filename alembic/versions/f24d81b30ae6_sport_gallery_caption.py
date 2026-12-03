"""Store gallery captions separately from alternative text."""

import sqlalchemy as sa
from alembic import op

revision = "f24d81b30ae6"
down_revision = "e14c7b9a3d62"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_gallery_images", sa.Column("caption", sa.String(200), nullable=False, server_default=""))
    op.execute("UPDATE sport_gallery_images SET caption = alt_text")


def downgrade():
    op.drop_column("sport_gallery_images", "caption")
