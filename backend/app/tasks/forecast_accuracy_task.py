"""Celery task for forecast accuracy tracking.

Runs daily at 01:00 UTC to process yesterday's forecasts and calculate accuracy metrics.
"""

from typing import Any

from celery import shared_task  # type: ignore[import-untyped]
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.services.forecast_accuracy_service import ForecastAccuracyService


@shared_task(name="tasks.update_forecast_accuracy")  # type: ignore[untyped-decorator]
def update_forecast_accuracy() -> dict[str, Any]:
    """
    Daily task to update forecast accuracy metrics.

    Processes forecasts from the last 24 hours, matching them with actual values
    and calculating rolling accuracy and degradation alerts.

    Returns:
        Dictionary with:
        - processed_count: Number of actuals processed
        - experiments_updated: List of experiment IDs that were updated
        - degradation_alerts: List of experiments with accuracy degradation
    """
    import asyncio

    async def _async_update() -> dict[str, Any]:
        """Async implementation of accuracy update."""
        async_engine = create_async_engine(settings.DATABASE_URL)
        session_factory = async_sessionmaker(async_engine, expire_on_commit=False)
        try:
            async with session_factory() as db:
                service = ForecastAccuracyService(db)
                return await service.run_daily_accuracy_update(lookback_hours=24)
        finally:
            await async_engine.dispose()

    return asyncio.run(_async_update())
