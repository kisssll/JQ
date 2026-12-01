"""Журнал отдельных компенсаций за простой."""

import sqlalchemy as sa
from alembic import op

revision = "f6d52973c0ca"
down_revision = "f5e39a04d6c1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "business_downtime_compensations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("actor_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("source_kind", sa.String(10), nullable=False),
        sa.Column("source_id", sa.Integer, nullable=False),
        sa.Column("case_reference", sa.String(255), nullable=False),
        sa.Column("transfer_reference", sa.String(255), nullable=False, unique=True),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("outage_seconds", sa.Integer, nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source_kind IN ('beauty', 'sport')", name="ck_business_downtime_source"),
        sa.CheckConstraint("period_end > period_start AND period_price > 0 AND amount > 0",
                           name="ck_business_downtime_terms"),
        sa.UniqueConstraint("source_kind", "source_id", "case_reference", name="uq_business_downtime_case"),
    )


def downgrade():
    op.drop_table("business_downtime_compensations")
