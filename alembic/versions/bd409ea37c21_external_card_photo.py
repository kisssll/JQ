"""Тип стабильного VK-профиля и выбранное фото внешнего салона."""

import sqlalchemy as sa
from alembic import op

revision = "bd409ea37c21"
down_revision = "c711ab2a901f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("external_cards", sa.Column("vk_kind", sa.String(9)))
    op.execute("UPDATE external_cards SET vk_kind = CASE WHEN kind = 'organization' THEN 'community' ELSE 'personal' END")
    op.alter_column("external_cards", "vk_kind", nullable=False)
    op.create_check_constraint(
        "ck_external_card_vk_kind", "external_cards",
        "vk_kind IN ('personal','community') AND (kind <> 'organization' OR vk_kind = 'community')",
    )
    op.drop_constraint("uq_external_card_source", "external_cards", type_="unique")
    op.create_unique_constraint("uq_external_card_source", "external_cards", ["vk_kind", "vk_id"])
    op.create_table(
        "external_card_photos",
        sa.Column("card_id", sa.Integer, sa.ForeignKey("external_cards.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("origin", sa.String(8), nullable=False),
        sa.Column("jpeg", sa.LargeBinary, nullable=True),
        sa.CheckConstraint("origin IN ('cover','avatar','manual','removed') AND (jpeg IS NULL) = (origin = 'removed')",
                           name="ck_external_card_photo_origin"),
    )


def downgrade():
    op.drop_table("external_card_photos")
    op.drop_constraint("uq_external_card_source", "external_cards", type_="unique")
    op.create_unique_constraint("uq_external_card_source", "external_cards", ["kind", "vk_id"])
    op.drop_constraint("ck_external_card_vk_kind", "external_cards", type_="check")
    op.drop_column("external_cards", "vk_kind")
