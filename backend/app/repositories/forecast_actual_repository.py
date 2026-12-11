"""Repository for forecast actual values."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.forecast_actual import ForecastActual

DEFAULT_LIMIT = 1000
MAX_LIMIT = 10_000


def _clamp_pagination(limit: int, offset: int) -> tuple[int, int]:
    """Clamp pagination inputs to safe non-negative bounded values."""
    safe_offset = max(0, offset)
    safe_limit = min(max(limit, 0), MAX_LIMIT)
    return safe_limit, safe_offset


def _require_finite(name: str, value: float) -> float:
    """Validate that a numeric measurement is finite (not NaN/Inf or bool)."""
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


class ForecastActualRepository:
    """Repository for CRUD operations on forecast actuals."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(
        self,
        experiment_id: int,
        forecast_time: datetime,
        valid_time: datetime,
        predicted_value: float,
        actual_value: float,
        model_id: str,
    ) -> ForecastActual:
        """Create a new forecast actual record."""
        if experiment_id <= 0:
            raise ValueError("experiment_id must be positive")
        predicted = _require_finite("predicted_value", predicted_value)
        actual = _require_finite("actual_value", actual_value)
        normalized_model_id = model_id.strip()
        if not normalized_model_id:
            raise ValueError("model_id must not be empty")

        error = predicted - actual

        forecast_actual = ForecastActual(
            experiment_id=experiment_id,
            forecast_time=forecast_time,
            valid_time=valid_time,
            predicted_value=predicted,
            actual_value=actual,
            error=error,
            model_id=normalized_model_id,
        )

        self.db.add(forecast_actual)
        await self.db.commit()
        await self.db.refresh(forecast_actual)
        return forecast_actual

    async def get_by_experiment(
        self,
        experiment_id: int,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> list[ForecastActual]:
        """Get forecast actuals for an experiment.

        Uses composite index (experiment_id, valid_time) for fast retrieval.
        Batch processing recommended for large result sets.
        """
        if experiment_id <= 0:
            return []
        safe_limit, safe_offset = _clamp_pagination(limit, offset)
        if safe_limit == 0:
            return []

        stmt = (
            select(ForecastActual)
            .where(ForecastActual.experiment_id == experiment_id)
            .order_by(ForecastActual.valid_time, ForecastActual.id)
            .limit(safe_limit)
            .offset(safe_offset)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_by_experiments(
        self,
        experiment_ids: Sequence[int],
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> list[ForecastActual]:
        """Get forecast actuals across multiple experiments with empty-list guard."""
        valid_ids = list(dict.fromkeys(eid for eid in experiment_ids if eid > 0))
        if not valid_ids:
            return []
        safe_limit, safe_offset = _clamp_pagination(limit, offset)
        if safe_limit == 0:
            return []

        stmt = (
            select(ForecastActual)
            .where(ForecastActual.experiment_id.in_(valid_ids))
            .order_by(ForecastActual.valid_time, ForecastActual.id)
            .limit(safe_limit)
            .offset(safe_offset)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_by_time_range(
        self,
        experiment_id: int,
        start_time: datetime,
        end_time: datetime,
        model_id: str | None = None,
        *,
        limit: int | None = None,
    ) -> list[ForecastActual]:
        """Get forecast actuals within a time range.

        Uses composite index for optimal performance.
        """
        if experiment_id <= 0 or end_time < start_time:
            return []

        safe_limit: int | None = None
        if limit is not None:
            safe_limit = min(max(limit, 0), MAX_LIMIT)
            if safe_limit == 0:
                return []

        stmt = select(ForecastActual).where(
            ForecastActual.experiment_id == experiment_id,
            ForecastActual.valid_time >= start_time,
            ForecastActual.valid_time <= end_time,
        )

        normalized_model_id = model_id.strip() if model_id is not None else None
        if normalized_model_id:
            stmt = stmt.where(ForecastActual.model_id == normalized_model_id)

        stmt = stmt.order_by(ForecastActual.valid_time, ForecastActual.id)
        if safe_limit is not None:
            stmt = stmt.limit(safe_limit)

        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def list_experiment_ids_since(
        self,
        since: datetime,
        *,
        limit: int = MAX_LIMIT,
    ) -> list[int]:
        """Return distinct experiment IDs with actuals recorded on or after ``since``."""
        safe_limit = min(max(limit, 0), MAX_LIMIT)
        if safe_limit == 0:
            return []

        stmt = (
            select(ForecastActual.experiment_id)
            .where(ForecastActual.valid_time >= since)
            .distinct()
            .order_by(ForecastActual.experiment_id)
            .limit(safe_limit)
        )
        result = await self.db.execute(stmt)
        return [int(exp_id) for exp_id in result.scalars().all()]

    async def count_by_experiment(self, experiment_id: int) -> int:
        """Count total actuals for an experiment."""
        if experiment_id <= 0:
            return 0

        stmt = (
            select(func.count())
            .select_from(ForecastActual)
            .where(ForecastActual.experiment_id == experiment_id)
        )
        result = await self.db.execute(stmt)
        count = result.scalar()
        return int(count) if count is not None else 0

    async def delete_by_experiment(self, experiment_id: int) -> int:
        """Delete all actuals for an experiment. Returns count deleted."""
        if experiment_id <= 0:
            return 0

        stmt = delete(ForecastActual).where(
            ForecastActual.experiment_id == experiment_id
        )
        result = await self.db.execute(stmt)
        await self.db.commit()
        rowcount = getattr(result, "rowcount", None)
        if (
            not isinstance(rowcount, bool)
            and isinstance(rowcount, int)
            and rowcount > 0
        ):
            return rowcount
        return 0
