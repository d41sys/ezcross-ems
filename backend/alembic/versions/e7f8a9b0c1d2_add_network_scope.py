"""add network scope to simulationscope enum and widen strategy constraint

Revision ID: e7f8a9b0c1d2
Revises: c4d5e6f7a8b9
Create Date: 2026-06-28

Adds the NETWORK value to the native PostgreSQL ``simulationscope`` enum and
widens the ``ck_strategy_scope_target`` check constraint so a strategy may have
``scope='NETWORK'`` with both ``building_id`` and ``lec_id`` NULL (member LECs
are stored in ``parameters['lec_ids']``).
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7f8a9b0c1d2"
down_revision: str | None = "c4d5e6f7a8b9"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE cannot run inside a transaction block on older
    # PostgreSQL; commit first, then add the value idempotently. The value must
    # be committed before the new constraint can reference 'NETWORK'.
    op.execute("COMMIT")
    op.execute("ALTER TYPE simulationscope ADD VALUE IF NOT EXISTS 'NETWORK'")

    op.drop_constraint("ck_strategy_scope_target", "strategies", type_="check")
    op.create_check_constraint(
        "ck_strategy_scope_target",
        "strategies",
        "(scope = 'BUILDING' AND building_id IS NOT NULL AND lec_id IS NULL) OR "
        "(scope = 'LEC' AND lec_id IS NOT NULL AND building_id IS NULL) OR "
        "(scope = 'NETWORK' AND building_id IS NULL AND lec_id IS NULL)",
    )


def downgrade() -> None:
    # Restore the original two-scope constraint. PostgreSQL cannot drop an enum
    # value, so 'NETWORK' remains in the type (harmless if unused).
    op.drop_constraint("ck_strategy_scope_target", "strategies", type_="check")
    op.create_check_constraint(
        "ck_strategy_scope_target",
        "strategies",
        "(scope = 'BUILDING' AND building_id IS NOT NULL AND lec_id IS NULL) OR "
        "(scope = 'LEC' AND lec_id IS NOT NULL AND building_id IS NULL)",
    )
