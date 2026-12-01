"""Keep gift recipient and buyer details separate from payment records."""
from alembic import op
import sqlalchemy as sa

revision = "b7e9204d6c31"
down_revision = "6e374b93c021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sport_gift_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("payment_id", sa.Integer(), sa.ForeignKey("sport_payments.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("request_key", sa.String(36), nullable=False, unique=True),
        sa.Column("buyer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("buyer_name", sa.String(100), nullable=False),
        sa.Column("buyer_phone", sa.String(24), nullable=False),
        sa.Column("giver_name", sa.String(100), nullable=False),
        sa.Column("recipient_name", sa.String(100), nullable=False),
        sa.Column("anonymous", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.create_index("ix_sport_gift_orders_buyer_id", "sport_gift_orders", ["buyer_id"])


def downgrade():
    op.drop_index("ix_sport_gift_orders_buyer_id", table_name="sport_gift_orders")
    op.drop_table("sport_gift_orders")
