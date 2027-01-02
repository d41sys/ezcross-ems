"""fail scheduled runs that no worker has

Revision ID: 7e5f92a064bd
Revises: 8e4a443748de
Create Date: 2027-01-02 09:42:14.009395

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '7e5f92a064bd'
down_revision: Union[str, None] = '8e4a443748de'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Their schedules would never take "Run now" again. No run may take three hours.
    op.execute(
        """
        UPDATE experiments
        SET status = 'failed',
            completed_at = now(),
            error_message = 'The run was never finished. Start it again.'
        WHERE source_schedule_id IS NOT NULL
          AND status IN ('queued', 'running')
          AND (task_id IS NULL OR created_at < now() - interval '3 hours')
        """
    )


def downgrade() -> None:
    """What was queued or running is not known any more."""
