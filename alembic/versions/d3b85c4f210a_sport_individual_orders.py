"""Индивидуальные заказы спортивных клубов.

Revision ID: d3b85c4f210a
Revises: 8732df4060f1
"""
from alembic import op
import sqlalchemy as sa

revision = "d3b85c4f210a"
down_revision = "8732df4060f1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sport_order_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("applicant_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("application", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("organization_id", sa.Integer, sa.ForeignKey("sport_organizations.id", ondelete="SET NULL")),
        sa.Column("order", sa.JSON),
        sa.Column("recorded_at", sa.DateTime(timezone=True)),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            '("order" IS NULL AND recorded_at IS NULL AND starts_at IS NULL AND ends_at IS NULL) OR '
            '("order" IS NOT NULL AND recorded_at IS NOT NULL AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at)',
            name="ck_sport_order_period",
        ),
    )
    op.create_index("ix_sport_order_period", "sport_order_requests", ["organization_id", "starts_at", "ends_at"])
    op.add_column("sport_organizations", sa.Column("individual_order", sa.Boolean, nullable=False, server_default=sa.false()))
    op.execute("""
        CREATE FUNCTION protect_sport_order_terms() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.recorded_at IS NOT NULL THEN
                RAISE EXCEPTION 'Согласованная редакция заказа сохраняется без изменений';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER protect_sport_order_terms
        BEFORE UPDATE OF "order", application, recorded_at, starts_at, ends_at ON sport_order_requests
        FOR EACH ROW EXECUTE FUNCTION protect_sport_order_terms()
    """)


def downgrade():
    op.drop_column("sport_organizations", "individual_order")
    op.drop_table("sport_order_requests")
    op.execute("DROP FUNCTION protect_sport_order_terms()")
