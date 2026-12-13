"""add tariff_profiles table

Revision ID: b2c3d4e5f6a2
Revises: 31fbdc18e56c
Create Date: 2026-12-13 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a2"
down_revision: str | None = "31fbdc18e56c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tariff_profiles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False, server_default="NL"),
        sa.Column(
            "tariff_type",
            sa.String(length=40),
            nullable=False,
            server_default="tou_windows",
        ),
        sa.Column(
            "currency", sa.String(length=8), nullable=False, server_default="EUR"
        ),
        sa.Column(
            "demand_charge_eur_per_kw",
            sa.Float(),
            nullable=False,
            server_default="0.0",
        ),
        sa.Column(
            "fixed_monthly_eur",
            sa.Float(),
            nullable=False,
            server_default="0.0",
        ),
        sa.Column(
            "feed_in_eur_per_kwh",
            sa.Float(),
            nullable=False,
            server_default="0.07",
        ),
        sa.Column(
            "config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tariff_profiles_user_id",
        "tariff_profiles",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_tariff_profiles_workspace_id",
        "tariff_profiles",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_tariff_profiles_workspace_id", table_name="tariff_profiles")
    op.drop_index("ix_tariff_profiles_user_id", table_name="tariff_profiles")
    op.drop_table("tariff_profiles")
