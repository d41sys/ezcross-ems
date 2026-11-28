"""ForecastTask model for persistent forecast workbench configurations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ForecastTask(Base):
    __tablename__ = "forecast_tasks"
    __table_args__ = (
        Index("ix_forecast_tasks_workspace_id", "workspace_id"),
        Index("ix_forecast_tasks_owner_id", "owner_id"),
        Index("ix_forecast_tasks_forecast_type", "forecast_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    forecast_type: Mapped[str] = mapped_column(String(64), nullable=False)

    # Historical data source snapshot & parameters
    historical_source: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sa.text("'{}'::jsonb")
    )
    start_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    end_date: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Dataset binding & column mapping
    dataset_id: Mapped[int | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True
    )
    target_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timestamp_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    series_id_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    column_mappings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sa.text("'{}'::jsonb")
    )

    # EDA profile and data fingerprint
    eda_profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    dataset_fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Multivariate covariates
    use_multivariate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa.text("false")
    )
    covariate_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    covariate_provider_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sa.text("'{}'::jsonb")
    )
    feature_pack: Mapped[str | None] = mapped_column(String(64), nullable=True)
    selected_covariates: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=sa.text("'[]'::jsonb")
    )

    # Model configuration (standard & advanced)
    model_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="auto", server_default="auto"
    )
    metrics: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=sa.text("'[]'::jsonb")
    )
    primary_metric: Mapped[str | None] = mapped_column(String(32), nullable=True)
    advanced_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sa.text("'{}'::jsonb")
    )

    # Execution & scheduling state
    latest_experiment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schedule_policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
