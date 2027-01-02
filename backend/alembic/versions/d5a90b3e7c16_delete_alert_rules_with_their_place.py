"""delete alert rules with their environment or workspace

Revision ID: d5a90b3e7c16
Revises: 8c2e6f4a1b93
Create Date: 2027-01-02 13:14:22.904671

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'd5a90b3e7c16'
down_revision: Union[str, None] = '8c2e6f4a1b93'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _on_delete(action: str) -> None:
    for column, table in (('workspace_id', 'workspaces'), ('environment_id', 'environments')):
        name = f'alert_rules_{column}_fkey'
        op.drop_constraint(name, 'alert_rules', type_='foreignkey')
        op.create_foreign_key(name, 'alert_rules', table, [column], ['id'], ondelete=action)


def upgrade() -> None:
    _on_delete('CASCADE')


def downgrade() -> None:
    _on_delete('SET NULL')
