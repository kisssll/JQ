"""Store the monthly breakdown of sport transfers."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "6e374b93c021"
down_revision = "82e47ac65fb1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_payments", sa.Column("period_parts", postgresql.JSONB(none_as_null=True)))
    op.execute("""
        UPDATE sport_organizations
        SET payment_settings = (
            jsonb_build_object('proration_method', 'daily', 'proration_start_day', 11)
            || CASE WHEN jsonb_typeof(payment_settings::jsonb) = 'object'
                THEN payment_settings::jsonb ELSE '{}'::jsonb END
            || jsonb_build_object('include_next_month', true)
        )::json
        WHERE slug = 'sparta'
    """)


def downgrade():
    op.execute("""
        UPDATE sport_organizations
        SET payment_settings = (payment_settings::jsonb - 'include_next_month')::json
        WHERE jsonb_typeof(payment_settings::jsonb) = 'object'
          AND jsonb_exists(payment_settings::jsonb, 'include_next_month')
    """)
    op.drop_column("sport_payments", "period_parts")
