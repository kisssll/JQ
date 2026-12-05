"""Store staff corrections to payment reporting assignments."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "d819cbb274a0"
down_revision = "cb94a7e38d20"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sport_payments", sa.Column("report_assignment", JSONB(), nullable=True))


def downgrade():
    op.drop_column("sport_payments", "report_assignment")
