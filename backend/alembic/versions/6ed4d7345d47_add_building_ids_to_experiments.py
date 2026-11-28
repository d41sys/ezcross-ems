"""add building_ids to experiments

Revision ID: 6ed4d7345d47
Revises: ce304a624196
Create Date: 2026-08-28 17:36:57.596912

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '6ed4d7345d47'
down_revision: Union[str, None] = 'ce304a624196'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'experiments',
        sa.Column(
            'building_ids',
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )


def downgrade() -> None:
    op.drop_column('experiments', 'building_ids')
