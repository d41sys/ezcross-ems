"""Celery task for forecast accuracy tracking.

Runs daily at 01:00 UTC to process yesterday's forecasts and calculate accuracy metrics.
"""

from datetime import datetime, timedelta
from typing import Any

from celery import shared_task  # type: ignore[import-untyped]

from app.core.database import AsyncSessionLocal
from app.services.forecast_accuracy_service import ForecastAccuracyService


@shared_task(name="tasks.update_forecast_accuracy")  # type: ignore[untyped-decorator]
def update_forecast_accuracy() -> dict[str, Any]:
    """
    Daily task to update forecast accuracy metrics.

    Processes forecasts from the last 24 hours, matching them with actual values
    and calculating errors. Runs incrementally to avoid full-table scans.

    Returns:
        Dictionary with:
        - processed_count: Number of actuals processed
        - experiments_updated: List of experiment IDs that were updated
        - degradation_alerts: List of experiments with accuracy degradation
    """
    import asyncio

    async def _async_update() -> dict[str, Any]:
        """Async implementation of accuracy update."""
        async with AsyncSessionLocal() as db:
            ForecastAccuracyService(db)

            # Calculate cutoff time (process last 24 hours only)
            datetime.utcnow() - timedelta(days=1)

            # TODO: Get list of experiments with forecasts in last 24h
            # For now, this is a placeholder - will be implemented when we have
            # a method to query experiments by forecast time

            # Placeholder response
            return {
                "processed_count": 0,
                "experiments_updated": [],
                "degradation_alerts": [],
            }

    # Run async function in event loop
    return asyncio.run(_async_update())
