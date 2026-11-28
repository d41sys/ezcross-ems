"""add rebase forecasting fields

Revision ID: c8f12d4e9a77
Revises: a9b8c7d6e5f4
Create Date: 2026-05-27 01:35:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f12d4e9a77"
down_revision: str | None = "a9b8c7d6e5f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "experiments",
        sa.Column(
            "time_series_inputs",
            postgresql.JSON(astext_type=sa.Text()),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
    )
    op.add_column(
        "experiments",
        sa.Column("target_role", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("forecast_horizon_steps", sa.Integer(), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column("validation_window_days", sa.Integer(), nullable=True),
    )
    op.add_column(
        "experiments",
        sa.Column(
            "model_selection",
            postgresql.JSON(astext_type=sa.Text()),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("experiments", "model_selection")
    op.drop_column("experiments", "validation_window_days")
    op.drop_column("experiments", "forecast_horizon_steps")
    op.drop_column("experiments", "target_role")
    op.drop_column("experiments", "time_series_inputs")
