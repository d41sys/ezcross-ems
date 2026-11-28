from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import ExperimentStatus

if TYPE_CHECKING:
    from app.models.forecast_actual import ForecastActual


class Experiment(Base):
    __tablename__ = "experiments"
    __table_args__ = (
        Index("ix_experiments_created_by", "created_by"),
        Index("ix_experiments_environment_id", "environment_id"),
        Index("ix_experiments_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True
    )
    environment_id: Mapped[int | None] = mapped_column(
        ForeignKey("environments.id", ondelete="SET NULL"), nullable=True
    )
    source_schedule_id: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    created_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    engine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    service: Mapped[str] = mapped_column(String(32), nullable=False)

    dataset_id: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    target_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    baseline_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    covariate_columns: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default=sa.text("'[]'::json")
    )
    time_series_inputs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list, server_default=sa.text("'[]'::json")
    )
    target_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    forecast_horizon_days: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=1, server_default="1"
    )
    forecast_horizon_steps: Mapped[int | None] = mapped_column(
        sa.Integer, nullable=True
    )
    validation_window_days: Mapped[int | None] = mapped_column(
        sa.Integer, nullable=True
    )
    model_selection: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=sa.text("'{}'::json")
    )

    # Probabilistic + backtest options (forecasting). Nullable → the runner
    # defaults to a p10/p50/p90 fan and no backtest when unset.
    quantile_levels: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    backtest_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # MetaLearn day-ahead aggregator engine config (dataset_name, buildings,
    # random_seed, simulation_start/end_time_step). Unused by other engines.
    metalearn_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # Weather covariate crawl (Open-Meteo). Unset → no crawl.
    weather_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    latitude: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(sa.Float, nullable=True)

    # Forecast → optimization coupling.
    forecast_source_experiment_id: Mapped[int | None] = mapped_column(
        sa.Integer, nullable=True
    )
    robust_quantile: Mapped[str | None] = mapped_column(String(16), nullable=True)

    forecast_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("forecast_tasks.id", ondelete="SET NULL"), nullable=True
    )
    forecast_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    forecast_sources: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # Forecast-playground model config: requested model, validated per-model
    # params and lookback windows, horizon hours, auto candidates, primary
    # metric. Read by the runner and forwarded to the forecasting workflow.
    forecast_run_config: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )

    # Clone lineage.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("experiments.id", ondelete="SET NULL"), nullable=True
    )

    # Optimisation targeting: scope ('building' | 'lec' | 'all'), explicit
    # building selection, and the LEC whose member buildings are optimised.
    optimization_scope: Mapped[str | None] = mapped_column(String(16), nullable=True)
    building_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    lec_id: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    algorithm_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    kpi_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    status: Mapped[ExperimentStatus] = mapped_column(
        sa.Enum(
            ExperimentStatus,
            name="experimentstatus",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        default=ExperimentStatus.QUEUED,
    )
    progress_pct: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    logs: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    results: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_sec: Mapped[float | None] = mapped_column(sa.Float, nullable=True)

    # Relationships
    forecast_actuals: Mapped[list[ForecastActual]] = relationship(
        "ForecastActual", back_populates="experiment", cascade="all, delete-orphan"
    )
