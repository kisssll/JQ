"""Merge staging catalog and sport payment migrations

Revision ID: c711ab2a901f
Revises: a920fad320a4, d819cbb274a0
Create Date: 2026-12-05 13:44:46.490569

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c711ab2a901f'
down_revision: Union[str, None] = ('a920fad320a4', 'd819cbb274a0')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
