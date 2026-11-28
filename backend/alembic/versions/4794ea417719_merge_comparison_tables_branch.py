"""merge comparison tables branch

Revision ID: 4794ea417719
Revises: 41c1230a6a5e, ae0444666422
Create Date: 2026-04-13 00:42:35.470638

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "4794ea417719"
down_revision: str | None = ("41c1230a6a5e", "ae0444666422")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
