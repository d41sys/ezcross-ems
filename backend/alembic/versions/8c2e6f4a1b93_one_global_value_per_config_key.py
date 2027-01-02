"""one global value per config key

Revision ID: 8c2e6f4a1b93
Revises: 3b7c1d9e5f20
Create Date: 2027-01-02 13:12:07.552913

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '8c2e6f4a1b93'
down_revision: Union[str, None] = '3b7c1d9e5f20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Of several rows with one key, the value that a person set last stays.
    op.execute(
        """
        DELETE FROM config_parameters
        WHERE id IN (
            SELECT id
            FROM (
                SELECT id,
                       row_number() OVER (
                           PARTITION BY scope, scope_id, key
                           ORDER BY (updated_by IS NULL), updated_at DESC, id DESC
                       ) AS place
                FROM config_parameters
            ) AS ranked
            WHERE place > 1
        )
        """
    )
    op.drop_constraint('uq_config_scope_key', 'config_parameters', type_='unique')
    op.create_unique_constraint(
        'uq_config_scope_key',
        'config_parameters',
        ['scope', 'scope_id', 'key'],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_constraint('uq_config_scope_key', 'config_parameters', type_='unique')
    op.create_unique_constraint(
        'uq_config_scope_key', 'config_parameters', ['scope', 'scope_id', 'key']
    )
