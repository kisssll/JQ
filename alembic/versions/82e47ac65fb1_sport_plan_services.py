"""Link individual tariffs to explicitly selected services."""

import sqlalchemy as sa
from alembic import op

revision = "82e47ac65fb1"
down_revision = "71f53cd8bb20"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_membership_plans", sa.Column("service_ids", sa.JSON(), nullable=False, server_default="[]"))
    op.execute("""
        UPDATE sport_membership_plans p SET service_ids = to_json(ARRAY[s.id])
        FROM sport_services s
        WHERE s.organization_id = p.organization_id AND s.is_active
          AND coalesce(p.booking_kind, p.code) = 'individual'
          AND NOT EXISTS (SELECT 1 FROM sport_services other
                          WHERE other.organization_id = s.organization_id AND other.is_active AND other.id <> s.id)
    """)


def downgrade():
    op.drop_column("sport_membership_plans", "service_ids")
