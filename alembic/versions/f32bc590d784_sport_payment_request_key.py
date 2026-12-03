"""Deduplicate manual payments and link individual receipts to bookings."""

import sqlalchemy as sa
from alembic import op

revision = "f32bc590d784"
down_revision = "fdb8a742c31e"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_payments", sa.Column("request_key", sa.String(length=36), nullable=True))
    op.create_unique_constraint("uq_sport_payment_request_key", "sport_payments", ["organization_id", "request_key"])
    columns = sa.inspect(op.get_bind()).get_columns("sport_payments")
    if any(column["name"] == "booking_id" for column in columns):
        # The previous production release already created the link and its
        # unique constraint. Keep the data and align the foreign key action.
        op.drop_constraint("fk_sport_payment_booking", "sport_payments", type_="foreignkey")
    else:
        op.add_column("sport_payments", sa.Column("booking_id", sa.Integer(), nullable=True))
        op.create_unique_constraint("uq_sport_payment_booking", "sport_payments", ["booking_id"])
    op.create_foreign_key("fk_sport_payment_booking", "sport_payments", "sport_bookings", ["booking_id"], ["id"], ondelete="SET NULL")


def downgrade():
    columns = sa.inspect(op.get_bind()).get_columns("sport_payments")
    op.drop_constraint("fk_sport_payment_booking", "sport_payments", type_="foreignkey")
    if any(column["name"] == "access_scope" for column in columns):
        op.create_foreign_key("fk_sport_payment_booking", "sport_payments", "sport_bookings",
                              ["booking_id"], ["id"], ondelete="RESTRICT")
    else:
        op.drop_constraint("uq_sport_payment_booking", "sport_payments", type_="unique")
        op.drop_column("sport_payments", "booking_id")
    op.drop_constraint("uq_sport_payment_request_key", "sport_payments", type_="unique")
    op.drop_column("sport_payments", "request_key")
