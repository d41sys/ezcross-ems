"""add_simulation_progress_pct

Revision ID: e1bbe6bbe008
Revises: e99fc5bffe73
Create Date: 2026-07-23 01:46:04.561280

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e1bbe6bbe008'
down_revision: Union[str, None] = 'e99fc5bffe73'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = [col['name'] for col in inspector.get_columns('simulations')]
    if 'progress_pct' not in columns:
        op.add_column('simulations', sa.Column('progress_pct', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('simulations', 'progress_pct')
