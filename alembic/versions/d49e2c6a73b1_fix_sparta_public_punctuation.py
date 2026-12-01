"""Correct punctuation in Sparta's existing public descriptions."""

from alembic import op
import sqlalchemy as sa


revision = "d49e2c6a73b1"
down_revision = "b7e9204d6c31"
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    db.execute(sa.text(
        "UPDATE sport_coaches SET bio = :new_prefix || substring(bio from CAST(:start AS integer)) "
        "WHERE organization_id IN (SELECT id FROM sport_organizations WHERE slug = 'sparta') "
        "AND name = :name AND left(bio, :length) = :old_prefix"
    ), {"name": "Дмитриев Богдан Дмитриевич", "old_prefix": "Я Дмитриев Богдан Дмитриевич,",
        "new_prefix": "Я — Дмитриев Богдан Дмитриевич,", "length": len("Я Дмитриев Богдан Дмитриевич,"),
        "start": len("Я Дмитриев Богдан Дмитриевич,") + 1})
    db.execute(sa.text(
        "UPDATE sport_venues SET description = :new "
        "WHERE organization_id IN (SELECT id FROM sport_organizations WHERE slug = 'sparta') "
        "AND description = :old"
    ), {"old": "Дмитрий Давыдов ведёт занятия по самообороне, грэпплингу и джиу-джитсу",
        "new": "Дмитрий Давыдов ведёт занятия по самообороне, грэпплингу и джиу-джитсу."})


def downgrade():
    db = op.get_bind()
    db.execute(sa.text(
        "UPDATE sport_coaches SET bio = :old_prefix || substring(bio from CAST(:start AS integer)) "
        "WHERE organization_id IN (SELECT id FROM sport_organizations WHERE slug = 'sparta') "
        "AND name = :name AND left(bio, :length) = :new_prefix"
    ), {"name": "Дмитриев Богдан Дмитриевич", "old_prefix": "Я Дмитриев Богдан Дмитриевич,",
        "new_prefix": "Я — Дмитриев Богдан Дмитриевич,", "length": len("Я — Дмитриев Богдан Дмитриевич,"),
        "start": len("Я — Дмитриев Богдан Дмитриевич,") + 1})
    db.execute(sa.text(
        "UPDATE sport_venues SET description = :old "
        "WHERE organization_id IN (SELECT id FROM sport_organizations WHERE slug = 'sparta') "
        "AND description = :new"
    ), {"old": "Дмитрий Давыдов ведёт занятия по самообороне, грэпплингу и джиу-джитсу",
        "new": "Дмитрий Давыдов ведёт занятия по самообороне, грэпплингу и джиу-джитсу."})
