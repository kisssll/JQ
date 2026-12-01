"""Согласованные условия бизнес-заказа в записи платежа."""

import sqlalchemy as sa
from alembic import op

revision = "d7162fb48e31"
down_revision = "f0bd8a92c614"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("payments", sa.Column("order_terms", sa.JSON()))
    op.add_column("payments", sa.Column("licensed_from", sa.DateTime(timezone=True)))
    op.add_column("payments", sa.Column("licensed_until", sa.DateTime(timezone=True)))
    op.execute("""
        CREATE FUNCTION protect_beauty_payment_terms() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.order_terms IS NOT NULL THEN
                RAISE EXCEPTION 'Согласованная редакция заказа сохраняется без изменений';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER protect_beauty_payment_terms
        BEFORE UPDATE OF order_terms ON payments
        FOR EACH ROW EXECUTE FUNCTION protect_beauty_payment_terms()
    """)


def downgrade():
    op.execute("DROP TRIGGER protect_beauty_payment_terms ON payments")
    op.execute("DROP FUNCTION protect_beauty_payment_terms()")
    op.drop_column("payments", "order_terms")
    op.drop_column("payments", "licensed_until")
    op.drop_column("payments", "licensed_from")
