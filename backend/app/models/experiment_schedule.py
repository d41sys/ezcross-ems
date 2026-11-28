"""Experiment schedule model for recurring automated runs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ExperimentSchedule(Base):
    """A recurring experiment run defined by a cron/interval expression."""

    __tablename__ = "experiment_schedules"
    __table_args__ = (
        Index("ix_experiment_schedules_owner_id", "owner_id"),
        Index("ix_experiment_schedules_next_run_at", "next_run_at"),
        Index("ix_experiment_schedules_enabled", "enabled"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    forecast_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("forecast_tasks.id", ondelete="CASCADE"), nullable=True
    )
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # JSON copy of the ExperimentCreate payload that will be dispatched.
    template_config: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    # Schedule: cron expression OR an interval in seconds.
    cron_expression: Mapped[str | None] = mapped_column(String(128), nullable=True)
    interval_seconds: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.text("true")
    )
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_run_experiment_id: Mapped[int | None] = mapped_column(
        sa.Integer, nullable=True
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
