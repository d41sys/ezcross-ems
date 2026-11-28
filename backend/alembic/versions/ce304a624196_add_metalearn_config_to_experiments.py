"""add metalearn_config to experiments

Revision ID: ce304a624196
Revises: 40f81e7d1314
Create Date: 2026-08-28 11:11:25.145089

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'ce304a624196'
down_revision: Union[str, None] = '40f81e7d1314'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'experiments',
        sa.Column('metalearn_config', postgresql.JSON(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('experiments', 'metalearn_config')
