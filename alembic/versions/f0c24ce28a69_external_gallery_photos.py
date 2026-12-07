"""Модерация отдельных фото внешней карточки."""

import sqlalchemy as sa
from alembic import op

revision = "f0c24ce28a69"
down_revision = "a6c21db8e409"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "external_gallery_photos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("external_cards.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_url", sa.String(160), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(9), nullable=False),
        sa.Column("jpeg", sa.LargeBinary(), nullable=True),
        sa.UniqueConstraint("card_id", "source_url", "position", name="uq_external_gallery_position"),
        sa.CheckConstraint("position BETWEEN 1 AND 8", name="ck_external_gallery_position"),
        sa.CheckConstraint("state IN ('candidate','approved','removed') AND (jpeg IS NULL) = (state = 'removed')",
                           name="ck_external_gallery_state"),
    )


def downgrade():
    op.drop_table("external_gallery_photos")
