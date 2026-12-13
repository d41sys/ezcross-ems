"""add forecast champion policies and promotion events tables

Revision ID: c3d4e5f6a7b3
Revises: 31fbdc18e56c
Create Date: 2026-12-13 00:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b3"
down_revision: str | None = "31fbdc18e56c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forecast_champion_policies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("forecast_task_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "primary_metric",
            sa.String(length=32),
            server_default="smape",
            nullable=False,
        ),
        sa.Column(
            "min_improvement_pct",
            sa.Float(),
            server_default="2.0",
            nullable=False,
        ),
        sa.Column(
            "auto_promote_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("retrain_cron", sa.String(length=64), nullable=True),
        sa.Column("champion_experiment_id", sa.Integer(), nullable=True),
        sa.Column("champion_algorithm", sa.String(length=80), nullable=True),
        sa.Column("champion_metric_value", sa.Float(), nullable=True),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["forecast_task_id"],
            ["forecast_tasks.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["champion_experiment_id"],
            ["experiments.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_forecast_champion_policies_forecast_task_id",
        "forecast_champion_policies",
        ["forecast_task_id"],
        unique=True,
    )
    op.create_index(
        "ix_forecast_champion_policies_user_id",
        "forecast_champion_policies",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "forecast_promotion_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("forecast_task_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=32), nullable=False),
        sa.Column("previous_algorithm", sa.String(length=80), nullable=True),
        sa.Column("previous_experiment_id", sa.Integer(), nullable=True),
        sa.Column("previous_metric_value", sa.Float(), nullable=True),
        sa.Column("new_algorithm", sa.String(length=80), nullable=False),
        sa.Column("new_experiment_id", sa.Integer(), nullable=True),
        sa.Column("new_metric_value", sa.Float(), nullable=False),
        sa.Column("metric_name", sa.String(length=32), nullable=False),
        sa.Column("improvement_pct", sa.Float(), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["forecast_task_id"],
            ["forecast_tasks.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["new_experiment_id"],
            ["experiments.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_forecast_promotion_events_forecast_task_id",
        "forecast_promotion_events",
        ["forecast_task_id"],
        unique=False,
    )
    op.create_index(
        "ix_forecast_promotion_events_user_id",
        "forecast_promotion_events",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_forecast_promotion_events_created_at",
        "forecast_promotion_events",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_forecast_promotion_events_created_at",
        table_name="forecast_promotion_events",
    )
    op.drop_index(
        "ix_forecast_promotion_events_user_id",
        table_name="forecast_promotion_events",
    )
    op.drop_index(
        "ix_forecast_promotion_events_forecast_task_id",
        table_name="forecast_promotion_events",
    )
    op.drop_table("forecast_promotion_events")

    op.drop_index(
        "ix_forecast_champion_policies_user_id",
        table_name="forecast_champion_policies",
    )
    op.drop_index(
        "ix_forecast_champion_policies_forecast_task_id",
        table_name="forecast_champion_policies",
    )
    op.drop_table("forecast_champion_policies")
