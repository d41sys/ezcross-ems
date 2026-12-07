"""Celery task for forecast accuracy tracking.

Runs daily at 01:00 UTC to process yesterday's forecasts and calculate accuracy metrics.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from decimal import Decimal
from numbers import Real
from typing import Any, Protocol, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.services.forecast_accuracy_service import ForecastAccuracyService
from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

_MAX_LOOKBACK_HOURS = 8760

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:\s/]*:)[^@\s/]+@"),
        r"\1[REDACTED]@",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*\S+"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
)


class _AsyncResult(Protocol):
    id: str | None


class _CeleryTask[**P, R](Protocol):
    name: str

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R: ...

    def delay(self, *args: P.args, **kwargs: P.kwargs) -> _AsyncResult: ...

    def apply_async(
        self,
        args: tuple[Any, ...] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> _AsyncResult: ...


def _celery_task[**P, R](
    *,
    name: str,
) -> Callable[[Callable[P, R]], _CeleryTask[P, R]]:
    def _decorator(func: Callable[P, R]) -> _CeleryTask[P, R]:
        return cast(_CeleryTask[P, R], celery_app.task(name=name)(func))

    return _decorator


def _sanitize_error(exc: BaseException, *, max_len: int = 200) -> str:
    """Return a single-line, credential-redacted error summary."""
    raw = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        raw = type(exc).__name__
    for pattern, replacement in _SECRET_PATTERNS:
        raw = pattern.sub(replacement, raw)
    return raw[:max_len]


def _has_non_finite_value(value: Any) -> bool:
    if isinstance(value, (bool, int)):
        return False
    if isinstance(value, (float, Decimal)):
        return not math.isfinite(float(value))
    if isinstance(value, Real):
        return not math.isfinite(float(value))
    if isinstance(value, dict):
        return any(
            _has_non_finite_value(k) or _has_non_finite_value(v)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return any(_has_non_finite_value(item) for item in value)
    return False


def _validate_accuracy_result(result: object) -> dict[str, Any]:
    if not isinstance(result, dict):
        raise ValueError("Forecast accuracy service returned a non-dict payload")

    processed_count = result.get("processed_count")
    if (
        not isinstance(processed_count, int)
        or isinstance(processed_count, bool)
        or processed_count < 0
    ):
        raise ValueError(
            "Invalid processed_count in forecast accuracy result: expected non-negative int"
        )

    experiments_updated = result.get("experiments_updated")
    if not isinstance(experiments_updated, list) or any(
        not isinstance(exp_id, int) or isinstance(exp_id, bool) or exp_id <= 0
        for exp_id in experiments_updated
    ):
        raise ValueError(
            "Invalid experiments_updated in forecast accuracy result: expected list of positive ints"
        )

    degradation_alerts = result.get("degradation_alerts")
    if not isinstance(degradation_alerts, list) or any(
        not isinstance(alert, dict) for alert in degradation_alerts
    ):
        raise ValueError(
            "Invalid degradation_alerts in forecast accuracy result: expected list of dicts"
        )

    if _has_non_finite_value(result):
        raise ValueError("Forecast accuracy result contains non-finite numeric values")

    return {
        "processed_count": processed_count,
        "experiments_updated": list(experiments_updated),
        "degradation_alerts": list(degradation_alerts),
    }


def _failure_payload(error_message: str) -> dict[str, Any]:
    return {
        "status": "failed",
        "processed_count": 0,
        "experiments_updated": [],
        "degradation_alerts": [],
        "error": error_message,
    }


async def _safe_rollback(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception as rollback_exc:
        logger.warning(
            "Forecast accuracy task DB rollback failed: %s",
            _sanitize_error(rollback_exc),
        )


async def _run_accuracy_update(*, lookback_hours: int = 24) -> dict[str, Any]:
    """Async implementation of daily forecast accuracy update."""
    if (
        not isinstance(lookback_hours, int)
        or isinstance(lookback_hours, bool)
        or not (1 <= lookback_hours <= _MAX_LOOKBACK_HOURS)
    ):
        error_msg = (
            f"Invalid lookback_hours: expected integer between 1 and "
            f"{_MAX_LOOKBACK_HOURS}"
        )
        logger.warning("Forecast accuracy update rejected: %s", error_msg)
        return _failure_payload(error_msg)

    async_engine = None
    try:
        async_engine = create_async_engine(settings.DATABASE_URL)
        session_factory = async_sessionmaker(async_engine, expire_on_commit=False)

        async with session_factory() as db:
            try:
                service = ForecastAccuracyService(db)
                raw_result = await service.run_daily_accuracy_update(
                    lookback_hours=lookback_hours
                )
                return _validate_accuracy_result(raw_result)
            except Exception as exc:
                sanitized = _sanitize_error(exc, max_len=200)
                logger.error(
                    "Forecast accuracy daily update failed (lookback_hours=%d): %s",
                    lookback_hours,
                    sanitized,
                )
                await _safe_rollback(db)
                return _failure_payload(sanitized)
    except Exception as exc:
        sanitized = _sanitize_error(exc, max_len=200)
        logger.error(
            "Forecast accuracy task infrastructure failure (lookback_hours=%d): %s",
            lookback_hours,
            sanitized,
        )
        return _failure_payload(sanitized)
    finally:
        if async_engine is not None:
            await async_engine.dispose()


@_celery_task(name="tasks.update_forecast_accuracy")
def update_forecast_accuracy() -> dict[str, Any]:
    """Daily task to update forecast accuracy metrics.

    Processes forecasts from the last 24 hours, matching them with actual values
    and calculating rolling accuracy and degradation alerts.

    Returns:
        Dictionary with:
        - processed_count: Number of actuals processed
        - experiments_updated: List of experiment IDs that were updated
        - degradation_alerts: List of experiments with accuracy degradation
    """
    return run_async_task(_run_accuracy_update, cleanup=None)
