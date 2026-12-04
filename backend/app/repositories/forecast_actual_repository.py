"""Repository for forecast actual values."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.forecast_actual import ForecastActual


class ForecastActualRepository:
    """Repository for CRUD operations on forecast actuals."""

    def __init__(self, db: AsyncSession):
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
        error = predicted_value - actual_value

        forecast_actual = ForecastActual(
            experiment_id=experiment_id,
            forecast_time=forecast_time,
            valid_time=valid_time,
            predicted_value=predicted_value,
            actual_value=actual_value,
            error=error,
            model_id=model_id,
        )

        self.db.add(forecast_actual)
        await self.db.commit()
        await self.db.refresh(forecast_actual)
        return forecast_actual

    async def get_by_experiment(
        self,
        experiment_id: int,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[ForecastActual]:
        """
        Get forecast actuals for an experiment.

        Uses composite index (experiment_id, valid_time) for fast retrieval.
        Batch processing recommended for large result sets.
        """
        stmt = (
            select(ForecastActual)
            .where(ForecastActual.experiment_id == experiment_id)
            .order_by(ForecastActual.valid_time)
            .limit(limit)
            .offset(offset)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_by_time_range(
        self,
        experiment_id: int,
        start_time: datetime,
        end_time: datetime,
        model_id: str | None = None,
    ) -> list[ForecastActual]:
        """
        Get forecast actuals within a time range.

        Uses composite index for optimal performance.
        """
        stmt = select(ForecastActual).where(
            ForecastActual.experiment_id == experiment_id,
            ForecastActual.valid_time >= start_time,
            ForecastActual.valid_time <= end_time,
        )

        if model_id:
            stmt = stmt.where(ForecastActual.model_id == model_id)

        stmt = stmt.order_by(ForecastActual.valid_time)

        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def list_experiment_ids_since(self, since: datetime) -> list[int]:
        """Return distinct experiment IDs with actuals recorded on or after ``since``."""
        stmt = (
            select(ForecastActual.experiment_id)
            .where(ForecastActual.valid_time >= since)
            .distinct()
            .order_by(ForecastActual.experiment_id)
        )
        result = await self.db.execute(stmt)
        return [int(exp_id) for exp_id in result.scalars().all()]

    async def count_by_experiment(self, experiment_id: int) -> int:
        """Count total actuals for an experiment."""
        from sqlalchemy import func

        stmt = select(func.count()).where(ForecastActual.experiment_id == experiment_id)
        result = await self.db.execute(stmt)
        return result.scalar() or 0

    async def delete_by_experiment(self, experiment_id: int) -> int:
        """Delete all actuals for an experiment. Returns count deleted."""
        from sqlalchemy import delete

        stmt = delete(ForecastActual).where(
            ForecastActual.experiment_id == experiment_id
        )
        result = await self.db.execute(stmt)
        await self.db.commit()
        return result.rowcount or 0  # type: ignore[attr-defined]
