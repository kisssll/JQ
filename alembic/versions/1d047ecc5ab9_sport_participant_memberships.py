"""Connect booking history and memberships to sport participants."""

import sqlalchemy as sa
from alembic import op

revision = "1d047ecc5ab9"
down_revision = "08f2cb47e429"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sport_participants",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organization_id", sa.Integer, sa.ForeignKey("sport_organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("identity_key", sa.String(128), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("age", sa.Integer),
        sa.UniqueConstraint("organization_id", "user_id", "identity_key", name="uq_sport_participant_identity"),
    )
    op.create_index("ix_sport_participants_organization_id", "sport_participants", ["organization_id"])
    op.create_index("ix_sport_participants_user_id", "sport_participants", ["user_id"])
    op.create_table(
        "sport_client_memberships",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("participant_id", sa.Integer, sa.ForeignKey("sport_participants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("plan_id", sa.Integer, sa.ForeignKey("sport_membership_plans.id", ondelete="SET NULL")),
        sa.Column("training_id", sa.Integer, sa.ForeignKey("sport_trainings.id", ondelete="SET NULL")),
        sa.Column("plan_name", sa.String(120), nullable=False),
        sa.Column("starts_on", sa.Date, nullable=False),
        sa.Column("ends_on", sa.Date),
    )
    op.create_index("ix_sport_client_memberships_participant_id", "sport_client_memberships", ["participant_id"])
    op.add_column("sport_bookings", sa.Column("participant_id", sa.Integer))
    op.create_foreign_key("fk_sport_booking_participant", "sport_bookings", "sport_participants",
                          ["participant_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_sport_bookings_participant_id", "sport_bookings", ["participant_id"])
    op.add_column("sport_payments", sa.Column("membership_id", sa.Integer))
    op.create_foreign_key("fk_sport_payment_membership", "sport_payments", "sport_client_memberships",
                          ["membership_id"], ["id"], ondelete="RESTRICT")
    op.create_unique_constraint("uq_sport_payment_membership", "sport_payments", ["membership_id"])
    identity = "CASE WHEN participant = 'self' THEN 'self' ELSE 'child:' || lower(trim(child_name)) END"
    op.execute(f"""
        INSERT INTO sport_participants (organization_id, user_id, identity_key, name, kind, age)
        SELECT DISTINCT ON (organization_id, client_id, {identity})
            organization_id, client_id, {identity},
            CASE WHEN participant = 'child' THEN child_name ELSE contact_name END, participant, child_age
        FROM sport_bookings
        WHERE participant = 'self' OR nullif(trim(child_name), '') IS NOT NULL
        ORDER BY organization_id, client_id, {identity}, created_at DESC, id DESC
    """)
    op.execute(f"""
        UPDATE sport_bookings AS booking SET participant_id = participant.id
        FROM sport_participants AS participant
        WHERE participant.organization_id = booking.organization_id AND participant.user_id = booking.client_id
            AND participant.identity_key = (
                CASE WHEN booking.participant = 'self' THEN 'self' ELSE 'child:' || lower(trim(booking.child_name)) END
            )
    """)


def downgrade():
    op.drop_column("sport_payments", "membership_id")
    op.drop_column("sport_bookings", "participant_id")
    op.drop_table("sport_client_memberships")
    op.drop_table("sport_participants")
