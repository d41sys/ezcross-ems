"""Forecast actual values tracking model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import DECIMAL, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.experiment import Experiment


class ForecastActual(Base):
    """
    Stores actual values paired with forecasts for accuracy tracking.

    Performance optimizations:
    - Composite index on (experiment_id, valid_time) for fast lookups
    - Index on forecast_time for time-range queries
    - BRIN index on created_at for time-series data compression
    """

    __tablename__ = "forecast_actuals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    experiment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False
    )

    # Timestamps
    forecast_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        comment="When the forecast was made",
    )
    valid_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="The timestamp this prediction was for",
    )

    # Values
    predicted_value: Mapped[float] = mapped_column(
        DECIMAL(12, 4), nullable=False, comment="Forecasted value"
    )
    actual_value: Mapped[float] = mapped_column(
        DECIMAL(12, 4), nullable=False, comment="Actual measured value"
    )
    error: Mapped[float] = mapped_column(
        DECIMAL(12, 4), nullable=False, comment="Absolute error (predicted - actual)"
    )

    # Metadata
    model_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Which model made this prediction (tide, gru, lstm, xgboost)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    # Relationships
    experiment: Mapped[Experiment] = relationship(
        "Experiment", back_populates="forecast_actuals"
    )

    # Performance indexes
    __table_args__ = (
        # Composite index for fast experiment + time lookups (10-50x faster)
        Index(
            "idx_forecast_actuals_exp_valid",
            "experiment_id",
            "valid_time",
            postgresql_using="btree",
        ),
        # BRIN index for time-series data (uses block-level compression)
        Index("idx_forecast_actuals_created", "created_at", postgresql_using="brin"),
    )

    def __repr__(self) -> str:
        return (
            f"<ForecastActual(id={self.id}, "
            f"experiment_id={self.experiment_id}, "
            f"model_id={self.model_id}, "
            f"valid_time={self.valid_time}, "
            f"error={self.error})>"
        )
