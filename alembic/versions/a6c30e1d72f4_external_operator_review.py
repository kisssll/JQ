"""Пачки операторов витрины и ссылки на фотографии VK."""

from alembic import op
import sqlalchemy as sa

revision = "a6c30e1d72f4"
down_revision = "e1f4a6b8c2d0"
branch_labels = None
depends_on = None

GALLERY_STATE = (
    "(state = 'removed' AND jpeg IS NULL AND vk_image_url IS NULL AND vk_target_url IS NULL) OR "
    "(state IN ('candidate','approved') AND ((jpeg IS NOT NULL AND vk_image_url IS NULL "
    "AND vk_target_url IS NULL) OR (jpeg IS NULL AND vk_image_url IS NOT NULL AND vk_target_url IS NOT NULL)))"
)


def upgrade():
    for name in ("lead_finder_review", "lead_finder_touched"):
        op.add_column("external_cards", sa.Column(name, sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_index("ix_external_cards_lead_review", "external_cards", ["lead_finder_touched", "announced_on", "id"],
                    postgresql_where=sa.text("lead_finder_review AND status = 'draft'"))
    op.create_table(
        "external_operator_reviews",
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("external_cards.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(8), server_default="review", nullable=False),
        sa.UniqueConstraint("actor_id", "batch", "position", name="uq_external_operator_batch_position"),
        sa.CheckConstraint("batch > 0 AND position BETWEEN 1 AND 50", name="ck_external_operator_position"),
        sa.CheckConstraint("state IN ('review','notify','notified','skipped','closed')",
                           name="ck_external_operator_state"),
    )
    op.add_column("external_gallery_photos", sa.Column("vk_image_url", sa.Text()))
    op.add_column("external_gallery_photos", sa.Column("vk_target_url", sa.String(160)))
    op.drop_constraint("ck_external_gallery_state", "external_gallery_photos", type_="check")
    op.create_check_constraint("ck_external_gallery_state", "external_gallery_photos", GALLERY_STATE)


def downgrade():
    op.drop_constraint("ck_external_gallery_state", "external_gallery_photos", type_="check")
    # Нельзя молча потерять прогресс или ссылки при откате живой миграции.
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM external_operator_reviews) OR
           EXISTS (SELECT 1 FROM external_gallery_photos WHERE vk_image_url IS NOT NULL) OR
           EXISTS (SELECT 1 FROM external_cards WHERE lead_finder_review) THEN
          RAISE EXCEPTION 'Сохраните данные обзора и галереи перед откатом';
        END IF;
    END $$""")
    op.drop_column("external_gallery_photos", "vk_target_url")
    op.drop_column("external_gallery_photos", "vk_image_url")
    op.create_check_constraint("ck_external_gallery_state", "external_gallery_photos",
                               "state IN ('candidate','approved','removed') AND (jpeg IS NULL) = (state = 'removed')")
    op.drop_table("external_operator_reviews")
    op.drop_index("ix_external_cards_lead_review", table_name="external_cards")
    op.drop_column("external_cards", "lead_finder_touched")
    op.drop_column("external_cards", "lead_finder_review")
