"""Recognize the retired sport entitlements revision applied to production."""

revision = "a6c904e7812b"
down_revision = "f807be39a45d"
branch_labels = None
depends_on = None


def upgrade():
    # Keep existing entitlements in databases that ran the original revision.
    # Fresh installations use the supported schema from the main branch.
    pass


def downgrade():
    pass
