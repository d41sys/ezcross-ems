"""keep the task of a simulation and of an environment run

Revision ID: 3b7c1d9e5f20
Revises: 7e5f92a064bd
Create Date: 2027-01-02 13:10:41.318204

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '3b7c1d9e5f20'
down_revision: Union[str, None] = '7e5f92a064bd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('simulations', sa.Column('task_id', sa.String(length=255), nullable=True))
    op.add_column('environment_runs', sa.Column('task_id', sa.String(length=255), nullable=True))
    # A simulation that waits can not be deleted or run again any more, so none may wait for
    # a worker that never had it. No run may take three hours.
    op.execute(
        """
        UPDATE simulations
        SET status = 'FAILED',
            completed_at = now(),
            error_message = 'The run was never finished. Start it again.'
        WHERE status IN ('PENDING', 'RUNNING')
          AND coalesce(started_at, created_at) < now() - interval '3 hours'
        """
    )


def downgrade() -> None:
    op.drop_column('environment_runs', 'task_id')
    op.drop_column('simulations', 'task_id')
