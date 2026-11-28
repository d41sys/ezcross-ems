"""add district_milp to algorithmtype enum

Revision ID: f9c0a1b2d3e4
Revises: d0f409aa42ff
Create Date: 2026-06-27

Adds the DISTRICT_MILP value to the native PostgreSQL ``algorithmtype`` enum so
LEC-scope simulations can select the multi-building district MILP routed through
ezcross-engine.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f9c0a1b2d3e4"
down_revision: str | None = "d0f409aa42ff"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE cannot run inside a transaction block on older
    # PostgreSQL; commit any open transaction first, then add the value
    # idempotently (IF NOT EXISTS supported on PG 12+).
    op.execute("COMMIT")
    op.execute(
        "ALTER TYPE algorithmtype ADD VALUE IF NOT EXISTS 'DISTRICT_MILP'"
    )


def downgrade() -> None:
    # PostgreSQL does not support removing a value from an enum type without
    # recreating it. Downgrade is a no-op: the unused value is harmless.
    pass
