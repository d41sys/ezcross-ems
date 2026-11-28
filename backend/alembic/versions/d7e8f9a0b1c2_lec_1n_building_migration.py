"""lec_1n_building_migration

Revision ID: a1b2c3d4e5f6
Revises: f82a3a301083
Create Date: 2026-04-28 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7e8f9a0b1c2"
down_revision: str | None = "be6fcfe4253e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Add nullable lec_id column to buildings
    op.add_column(
        "buildings",
        sa.Column(
            "lec_id",
            sa.Integer(),
            sa.ForeignKey("lecs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    # Add index on buildings.lec_id
    op.create_index("ix_buildings_lec_id", "buildings", ["lec_id"])

    # Backfill: set lec_id from lec_buildings using the row with highest id per building
    op.execute("""
        UPDATE buildings b
        SET    lec_id = sub.lec_id
        FROM   (
            SELECT DISTINCT ON (building_id) building_id, lec_id
            FROM   lec_buildings
            ORDER  BY building_id, id DESC
        ) sub
        WHERE b.id = sub.building_id
    """)

    # Drop the junction table
    op.drop_table("lec_buildings")


def downgrade() -> None:
    # Recreate lec_buildings junction table
    op.create_table(
        "lec_buildings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lec_id", sa.Integer(), nullable=False),
        sa.Column("building_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["building_id"], ["buildings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lec_id"], ["lecs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lec_id", "building_id", name="uq_lec_building"),
    )

    # Backfill lec_buildings from buildings.lec_id
    op.execute("""
        INSERT INTO lec_buildings (lec_id, building_id)
        SELECT lec_id, id
        FROM   buildings
        WHERE  lec_id IS NOT NULL
    """)

    # Drop index and column from buildings
    op.drop_index("ix_buildings_lec_id", table_name="buildings")
    op.drop_column("buildings", "lec_id")
