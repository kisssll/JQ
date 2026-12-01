"""Согласованные цены автопродления и подтверждения уведомлений."""

import sqlalchemy as sa
from alembic import op

revision = "f5e39a04d6c1"
down_revision = "d7162fb48e31"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("salons", sa.Column("renewal_agreement", sa.JSON()))
    op.add_column("salons", sa.Column("renewal_review_at", sa.DateTime(timezone=True)))
    op.create_table(
        "business_renewal_notices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("salon_id", sa.Integer, sa.ForeignKey("salons.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("agreement_key", sa.String(64), nullable=False),
        sa.Column("order_email", sa.String(254), nullable=False),
        sa.Column("reference", sa.String(255), nullable=False),
        sa.Column("new_amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("salon_id", "agreement_key", "effective_at", name="uq_business_renewal_effect"),
        sa.UniqueConstraint("salon_id", "agreement_key", "reference", name="uq_business_renewal_reference"),
    )


def downgrade():
    op.drop_table("business_renewal_notices")
    op.drop_column("salons", "renewal_review_at")
    op.drop_column("salons", "renewal_agreement")
