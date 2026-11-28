"""add_performance_indexes

Revision ID: b2c3d4e5f6a1
Revises: a1b2c3d4e5f6
Create Date: 2026-02-21 00:01:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a1"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_demand_profiles_building_demand",
        "demand_profiles",
        ["building_id", "demand_type"],
    )
    op.create_index(
        "ix_assets_project_type",
        "assets",
        ["project_id", "asset_type"],
    )
    op.create_index(
        "ix_scenarios_project",
        "scenarios",
        ["project_id"],
    )
    op.create_index(
        "ix_revenues_scenario",
        "revenue",
        ["scenario_id"],
    )
    op.create_index(
        "ix_buildings_project",
        "buildings",
        ["project_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_demand_profiles_building_demand", table_name="demand_profiles")
    op.drop_index("ix_assets_project_type", table_name="assets")
    op.drop_index("ix_scenarios_project", table_name="scenarios")
    op.drop_index("ix_revenues_scenario", table_name="revenue")
    op.drop_index("ix_buildings_project", table_name="buildings")
