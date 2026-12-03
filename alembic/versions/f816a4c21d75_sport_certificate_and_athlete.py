"""Certificate verification codes and optional athlete measurements."""
from alembic import op
import sqlalchemy as sa

revision = "f816a4c21d75"
down_revision = "f059d37ac618"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_gift_orders", sa.Column("certificate_code", sa.String(36), nullable=False,
                                                server_default=sa.text("gen_random_uuid()::text")))
    op.create_unique_constraint("uq_sport_certificate_code", "sport_gift_orders", ["certificate_code"])
    op.add_column("sport_participants", sa.Column("height_cm", sa.Numeric(5, 1)))
    op.add_column("sport_participants", sa.Column("weight_kg", sa.Numeric(5, 1)))


def downgrade():
    op.drop_column("sport_participants", "weight_kg")
    op.drop_column("sport_participants", "height_cm")
    op.drop_column("sport_gift_orders", "certificate_code")
