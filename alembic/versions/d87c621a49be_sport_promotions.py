"""Club membership promotions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "d87c621a49be"
down_revision = "293df713e942"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("sport_promotions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(64)),
        sa.Column("terms", JSONB(), nullable=False),
        sa.UniqueConstraint("organization_id", "code", name="uq_sport_promotion_code"))
    op.create_index("ix_sport_promotions_organization_id", "sport_promotions", ["organization_id"])


def downgrade():
    op.drop_table("sport_promotions")
