"""Store exact subscription amounts and customer payment review requests."""

import sqlalchemy as sa
from alembic import op

revision = "58ce127da06a"
down_revision = "4a5728ef039b"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("sport_payments", "amount", type_=sa.Numeric(14, 2), existing_type=sa.Integer())
    op.add_column("sport_payments", sa.Column("review_requested_at", sa.DateTime(timezone=True)))
    op.execute("""
        UPDATE sport_organizations
        SET payment_settings = (coalesce(payment_settings::jsonb, '{}'::jsonb)
            || jsonb_build_object('proration_method', 'daily', 'proration_start_day', 11)
            || CASE WHEN coalesce(payment_settings->>'qr_url', '') = ''
                THEN jsonb_build_object('method', 'qr', 'qr_url', '/static/sport/sparta/payment-qr.jpg')
                ELSE '{}'::jsonb END)::json
        WHERE slug = 'sparta'
    """)

    op.execute("""
        UPDATE sport_membership_plans AS plan SET monthly = TRUE
        FROM sport_organizations AS club
        WHERE plan.organization_id = club.id AND club.slug = 'sparta'
          AND plan.code IN ('base', 'unlimited') AND plan.monthly IS NULL
    """)


def downgrade():
    op.execute("""
        UPDATE sport_organizations SET payment_settings =
          (payment_settings::jsonb - 'proration_method' - 'proration_start_day')::json
        WHERE slug = 'sparta'
    """)
    op.execute("""
        UPDATE sport_organizations SET payment_settings =
          ((payment_settings::jsonb - 'qr_url') || jsonb_build_object('method', 'club'))::json
        WHERE slug = 'sparta' AND payment_settings->>'qr_url' = '/static/sport/sparta/payment-qr.jpg'
    """)
    op.drop_column("sport_payments", "review_requested_at")
    op.alter_column("sport_payments", "amount", type_=sa.Integer(), existing_type=sa.Numeric(14, 2),
                    postgresql_using="round(amount)::integer")
