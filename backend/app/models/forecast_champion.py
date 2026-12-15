"""SQLAlchemy models for Forecast Champion/Challenger policy and promotion audit log."""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ForecastChampionPolicy(Base):
    """Champion/challenger evaluation policy and current champion state for a ForecastTask."""

    __tablename__ = "forecast_champion_policies"
    __table_args__ = (
        Index(
            "ix_forecast_champion_policies_forecast_task_id",
            "forecast_task_id",
            unique=True,
        ),
        Index("ix_forecast_champion_policies_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    forecast_task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("forecast_tasks.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    primary_metric: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="smape",
        server_default="smape",
    )
    min_improvement_pct: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=2.0,
        server_default="2.0",
    )
    auto_promote_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=sa.text("true"),
    )
    retrain_cron: Mapped[str | None] = mapped_column(String(64), nullable=True)

    champion_experiment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("experiments.id", ondelete="SET NULL"),
        nullable=True,
    )
    champion_algorithm: Mapped[str | None] = mapped_column(String(80), nullable=True)
    champion_metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ForecastPromotionEvent(Base):
    """Immutable audit trail of automatic, scheduled, manual, and rollback promotions."""

    __tablename__ = "forecast_promotion_events"
    __table_args__ = (
        Index("ix_forecast_promotion_events_forecast_task_id", "forecast_task_id"),
        Index("ix_forecast_promotion_events_user_id", "user_id"),
        Index("ix_forecast_promotion_events_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    forecast_task_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("forecast_tasks.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    trigger: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_algorithm: Mapped[str | None] = mapped_column(String(80), nullable=True)
    previous_experiment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    new_algorithm: Mapped[str] = mapped_column(String(80), nullable=False)
    new_experiment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("experiments.id", ondelete="SET NULL"),
        nullable=True,
    )
    new_metric_value: Mapped[float] = mapped_column(Float, nullable=False)
    metric_name: Mapped[str] = mapped_column(String(32), nullable=False)
    improvement_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
