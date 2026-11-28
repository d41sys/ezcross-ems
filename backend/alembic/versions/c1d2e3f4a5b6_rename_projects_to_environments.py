"""rename projects to environments

Revision ID: c1d2e3f4a5b6
Revises: 74be083d52d5
Create Date: 2026-03-31 00:00:00.000000

"""

from __future__ import annotations

from alembic import op

revision = "c1d2e3f4a5b6"
down_revision = "74be083d52d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- Create new enum types ---
    op.execute("CREATE TYPE environmenttype AS ENUM ('BUILDING', 'LEC')")
    op.execute("CREATE TYPE environmentstatus AS ENUM ('DRAFT', 'PUBLISHED')")

    # --- Rename projects → environments ---
    op.execute("ALTER TABLE projects RENAME TO environments")

    # --- Add new columns ---
    op.execute(
        "ALTER TABLE environments "
        "ADD COLUMN environment_type environmenttype NOT NULL DEFAULT 'BUILDING'"
    )
    op.execute(
        "ALTER TABLE environments "
        "ADD COLUMN status environmentstatus NOT NULL DEFAULT 'DRAFT'"
    )

    # --- Migrate project_type → environment_type ---
    op.execute(
        "UPDATE environments SET environment_type = 'LEC' "
        "WHERE project_type IN ('DISTRICT', 'ENERGY_HUB')"
    )
    op.execute(
        "UPDATE environments SET environment_type = 'BUILDING' "
        "WHERE project_type = 'SINGLE_BUILDING'"
    )

    # --- Drop old project_type column ---
    op.execute("ALTER TABLE environments DROP COLUMN project_type")

    # --- Update indexes ---
    op.execute("DROP INDEX IF EXISTS ix_projects_user_id")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_environments_user_id ON environments (user_id)"
    )

    # -----------------------------------------------------------------------
    # Rename project_id → environment_id in child tables
    # -----------------------------------------------------------------------

    # buildings
    op.execute(
        "ALTER TABLE buildings DROP CONSTRAINT IF EXISTS buildings_project_id_fkey"
    )
    op.execute("ALTER TABLE buildings RENAME COLUMN project_id TO environment_id")
    op.execute(
        "ALTER TABLE buildings ADD CONSTRAINT buildings_environment_id_fkey "
        "FOREIGN KEY (environment_id) REFERENCES environments(id) ON DELETE CASCADE"
    )
    op.execute("DROP INDEX IF EXISTS ix_buildings_project")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_buildings_environment ON buildings (environment_id)"
    )

    # assets
    op.execute("ALTER TABLE assets DROP CONSTRAINT IF EXISTS assets_project_id_fkey")
    op.execute("ALTER TABLE assets RENAME COLUMN project_id TO environment_id")
    op.execute(
        "ALTER TABLE assets ADD CONSTRAINT assets_environment_id_fkey "
        "FOREIGN KEY (environment_id) REFERENCES environments(id) ON DELETE CASCADE"
    )
    op.execute("DROP INDEX IF EXISTS ix_assets_project_type")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_assets_environment_type ON assets (environment_id, asset_type)"
    )

    # scenarios
    op.execute(
        "ALTER TABLE scenarios DROP CONSTRAINT IF EXISTS scenarios_project_id_fkey"
    )
    op.execute("ALTER TABLE scenarios RENAME COLUMN project_id TO environment_id")
    op.execute(
        "ALTER TABLE scenarios ADD CONSTRAINT scenarios_environment_id_fkey "
        "FOREIGN KEY (environment_id) REFERENCES environments(id) ON DELETE CASCADE"
    )
    op.execute("DROP INDEX IF EXISTS ix_scenarios_project")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_scenarios_environment ON scenarios (environment_id)"
    )

    # lecs
    op.execute("ALTER TABLE lecs DROP CONSTRAINT IF EXISTS lecs_project_id_fkey")
    op.execute("ALTER TABLE lecs RENAME COLUMN project_id TO environment_id")
    op.execute(
        "ALTER TABLE lecs ADD CONSTRAINT lecs_environment_id_fkey "
        "FOREIGN KEY (environment_id) REFERENCES environments(id) ON DELETE CASCADE"
    )

    # -----------------------------------------------------------------------
    # Drop tables that are no longer needed
    # -----------------------------------------------------------------------
    op.execute("DROP TABLE IF EXISTS flexibility_estimates CASCADE")
    op.execute("DROP TABLE IF EXISTS revenue CASCADE")
    op.execute("DROP TABLE IF EXISTS audit_logs CASCADE")
    op.execute("DROP TABLE IF EXISTS demand_profiles CASCADE")
    op.execute("DROP TABLE IF EXISTS demo_sites CASCADE")
    op.execute("DROP TABLE IF EXISTS market_services CASCADE")
    op.execute("DROP TABLE IF EXISTS user_settings CASCADE")
    op.execute("DROP TABLE IF EXISTS todos CASCADE")

    # Drop old enum if it exists
    op.execute("DROP TYPE IF EXISTS projecttype")


def downgrade() -> None:
    raise NotImplementedError(
        "Downgrade from environments back to projects is not supported"
    )
