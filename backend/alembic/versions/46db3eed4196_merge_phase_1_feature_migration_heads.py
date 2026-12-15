"""merge phase 1 feature migration heads

Revision ID: 46db3eed4196
Revises: a1b2c3d4e5f1, b2c3d4e5f6a2, c3d4e5f6a7b3, d4e5f6a7b8c4
Create Date: 2026-12-15 22:52:06.535929

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "46db3eed4196"
down_revision: Union[str, None] = (
    "a1b2c3d4e5f1",
    "b2c3d4e5f6a2",
    "c3d4e5f6a7b3",
    "d4e5f6a7b8c4",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
