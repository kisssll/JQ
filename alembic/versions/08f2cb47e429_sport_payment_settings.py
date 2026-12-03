"""Add club payment settings and persist monthly payment dates."""

import sqlalchemy as sa
from alembic import op

revision = "08f2cb47e429"
down_revision = "f95aac72cbde"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_organizations", sa.Column("payment_settings", sa.JSON()))
    op.add_column("sport_payments", sa.Column("due_date", sa.Date()))
    op.add_column("sport_payments", sa.Column("valid_until", sa.Date()))
    clubs = sa.table("sport_organizations", sa.column("slug"), sa.column("payment_settings", sa.JSON()))
    op.get_bind().execute(clubs.update().where(clubs.c.slug == "sparta").values(
        payment_settings={"method": "club", "due_day": 5, "timezone": "Asia/Tomsk"}
    ))


def downgrade():
    op.drop_column("sport_payments", "valid_until")
    op.drop_column("sport_payments", "due_date")
    op.drop_column("sport_organizations", "payment_settings")
