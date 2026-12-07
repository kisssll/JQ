"""Track required first-login steps for admin-created accounts."""

import sqlalchemy as sa
from alembic import op

revision = "e1f4a6b8c2d0"
down_revision = "f0c24ce28a69"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("admin_onboarding_step", sa.String(length=24), nullable=True),
    )


def downgrade():
    op.drop_column("users", "admin_onboarding_step")
