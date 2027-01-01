"""one transformer capacity per community

Revision ID: c067f400d498
Revises: 8e4a443748de
Create Date: 2027-01-01 23:41:06.644518

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c067f400d498'
down_revision: Union[str, None] = '8e4a443748de'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The community panel saved the capacity as a parameter, and runs used that one when
    # it was above 0. From now on the two are saved together and runs read the column.
    op.execute(
        """
        UPDATE lecs SET transformer_capacity_kw = saved.kw
        FROM (
            SELECT scope_id,
                CASE WHEN jsonb_typeof(value_json) = 'number'
                    THEN (value_json #>> '{}')::double precision END AS kw
            FROM config_parameters
            WHERE scope = 'lec' AND key = 'lec.transformer_kw'
        ) AS saved
        WHERE lecs.id = saved.scope_id AND saved.kw > 0
        """
    )


def downgrade() -> None:
    # The capacity that was replaced is not kept.
    pass
