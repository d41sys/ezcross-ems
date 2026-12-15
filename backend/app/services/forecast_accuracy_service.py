"""Forecast accuracy calculation service with batch processing.

Performance optimizations:
- Vectorized NumPy operations (100x faster than row-by-row)
- Batch processing in chunks of 1000 rows
- Efficient time-window queries using composite indexes
"""

import logging
import math
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.experiment import Experiment
from app.repositories.forecast_actual_repository import ForecastActualRepository
from app.services.alert_rule_service import AlertRuleService

logger = logging.getLogger(__name__)


def _as_utc(value: datetime) -> datetime:
    """Normalize naive or aware datetimes to UTC so range comparisons never fail."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _normalize_zero(value: float) -> float:
    """Normalize IEEE-754 negative zero to positive 0.0."""
    return 0.0 if value == 0.0 else float(value)


def _validate_positive_int(value: Any, name: str) -> int:
    """Validate that an argument is a non-bool positive integer (>= 1)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer (>= 1), got {value!r}")
    return value


def _validate_finite_float(
    value: Any, name: str, *, allow_negative: bool = True
) -> float:
    """Validate that an argument is a finite non-bool real number."""
    if isinstance(value, bool) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    if not allow_negative and parsed < 0.0:
        raise ValueError(f"{name} must be non-negative (>= 0), got {value!r}")
    return _normalize_zero(parsed)


def _validate_model_id(model_id: Any) -> str | None:
    """Validate optional model_id filter."""
    if model_id is not None and not isinstance(model_id, str):
        raise ValueError(f"model_id must be a string or None, got {model_id!r}")
    return model_id


def _extract_finite_pair(row: Any) -> tuple[float, float] | None:
    """Extract a finite (predicted, actual) float pair from a row, or None if invalid."""
    predicted_raw = getattr(row, "predicted_value", None)
    actual_raw = getattr(row, "actual_value", None)
    if (
        predicted_raw is None
        or actual_raw is None
        or isinstance(predicted_raw, bool)
        or isinstance(actual_raw, bool)
    ):
        return None
    try:
        predicted = float(predicted_raw)
        actual = float(actual_raw)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(predicted) and math.isfinite(actual)):
        return None
    return predicted, actual


def _clamp_finite(value: float) -> float:
    """Clamp non-finite float overflow to sys.float_info.max and normalize -0.0."""
    if not math.isfinite(value):
        return sys.float_info.max
    return _normalize_zero(value)


def _compute_error_metrics(
    predicted: np.ndarray[Any, Any], actual: np.ndarray[Any, Any]
) -> tuple[float, float, float]:
    """Compute finite SMAPE, MAE, and RMSE without overflow or divide-by-zero warnings."""
    half_diff = np.abs(predicted / 2.0 - actual / 2.0)
    half_denom = np.abs(predicted) / 2.0 + np.abs(actual) / 2.0
    ratios = (
        np.divide(
            half_diff,
            half_denom,
            out=np.zeros_like(half_diff, dtype=np.float64),
            where=half_denom > 0.0,
        )
        * 2.0
    )
    smape = _normalize_zero(float(np.mean(ratios) * 100.0))

    max_mag = float(max(np.max(np.abs(predicted)), np.max(np.abs(actual))))
    if max_mag == 0.0:
        return smape, 0.0, 0.0

    scaled_err = np.abs(predicted / max_mag - actual / max_mag)
    with np.errstate(over="ignore"):
        mae_raw = max_mag * float(np.mean(scaled_err))
        rmse_raw = max_mag * float(np.sqrt(np.mean(scaled_err**2)))
    return smape, _clamp_finite(mae_raw), _clamp_finite(rmse_raw)


def _compute_smape_mae(
    predicted: np.ndarray[Any, Any], actual: np.ndarray[Any, Any]
) -> tuple[float, float]:
    """Compute finite SMAPE and MAE without overflow or divide-by-zero warnings."""
    smape, mae, _ = _compute_error_metrics(predicted, actual)
    return smape, mae


class ForecastAccuracyService:
    """Service for calculating forecast accuracy metrics."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = ForecastActualRepository(db)

    async def calculate_rolling_accuracy(
        self,
        experiment_id: int,
        window_days: int = 7,
        model_id: str | None = None,
    ) -> dict[str, float]:
        """
        Calculate rolling accuracy metrics for the last N days.

        Uses vectorized NumPy operations for 100x faster calculation
        compared to row-by-row processing.

        Args:
            experiment_id: Experiment to calculate accuracy for
            window_days: Number of days to look back (default: 7)
            model_id: Optional filter by model (tide, gru, lstm, xgboost)

        Returns:
            Dictionary with metrics:
            - smape: Symmetric Mean Absolute Percentage Error
            - mae: Mean Absolute Error
            - rmse: Root Mean Squared Error
            - r2: R-squared coefficient of determination
            - count: Number of data points
        """
        experiment_id = _validate_positive_int(experiment_id, "experiment_id")
        window_days = _validate_positive_int(window_days, "window_days")
        model_id = _validate_model_id(model_id)

        # Calculate time window
        end_time = datetime.now(UTC)
        start_time = end_time - timedelta(days=window_days)

        # Batch process actuals
        BATCH_SIZE = 1000
        offset = 0
        all_predicted: list[float] = []
        all_actual: list[float] = []

        while True:
            # Fetch batch using composite index for fast retrieval
            batch = await self.repo.get_by_experiment(
                experiment_id=experiment_id,
                limit=BATCH_SIZE,
                offset=offset,
            )

            if not batch:
                break

            # Filter by time window, model, and finite numeric pairs
            for row in batch:
                valid_time = getattr(row, "valid_time", None)
                if not isinstance(valid_time, datetime):
                    continue
                if not (start_time <= _as_utc(valid_time) <= end_time):
                    continue
                if model_id is not None and getattr(row, "model_id", None) != model_id:
                    continue
                pair = _extract_finite_pair(row)
                if pair is None:
                    continue
                all_predicted.append(pair[0])
                all_actual.append(pair[1])

            offset += BATCH_SIZE

            # Stop if we got fewer results than batch size
            if len(batch) < BATCH_SIZE:
                break

        # No valid data found
        if not all_predicted:
            return {
                "smape": 0.0,
                "mae": 0.0,
                "rmse": 0.0,
                "r2": 0.0,
                "count": 0,
            }

        # Vectorized NumPy calculations (100x faster than loops)
        predicted = np.array(all_predicted, dtype=np.float64)
        actual = np.array(all_actual, dtype=np.float64)

        smape, mae, rmse = _compute_error_metrics(predicted, actual)

        # R²: Coefficient of determination
        with np.errstate(over="ignore", invalid="ignore"):
            ss_res = float(np.sum((actual - predicted) ** 2))
            ss_tot = float(np.sum((actual - np.mean(actual)) ** 2))
        if ss_tot > 0.0 and math.isfinite(ss_res) and math.isfinite(ss_tot):
            r2_raw = 1.0 - (ss_res / ss_tot)
            r2 = _normalize_zero(r2_raw) if math.isfinite(r2_raw) else 0.0
        else:
            r2 = 0.0

        return {
            "smape": smape,
            "mae": mae,
            "rmse": rmse,
            "r2": r2,
            "count": len(all_predicted),
        }

    async def check_degradation_alert(
        self,
        experiment_id: int,
        baseline_smape: float,
        threshold_pct: float = 20.0,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Check if model accuracy has degraded beyond threshold.

        Args:
            experiment_id: Experiment to check
            baseline_smape: Baseline SMAPE to compare against
            threshold_pct: Degradation threshold percentage (default: 20%)
            model_id: Optional filter by model

        Returns:
            Dictionary with:
            - degraded: Boolean indicating if threshold exceeded
            - current_smape: Current rolling SMAPE
            - baseline_smape: Baseline SMAPE
            - degradation_pct: Percentage degradation
            - threshold_pct: Threshold that was checked
        """
        experiment_id = _validate_positive_int(experiment_id, "experiment_id")
        baseline = _validate_finite_float(
            baseline_smape, "baseline_smape", allow_negative=False
        )
        threshold = _validate_finite_float(threshold_pct, "threshold_pct")
        model_id = _validate_model_id(model_id)

        # Calculate current 7-day rolling accuracy
        metrics = await self.calculate_rolling_accuracy(
            experiment_id=experiment_id,
            window_days=7,
            model_id=model_id,
        )

        current_smape = _normalize_zero(float(metrics["smape"]))

        # Calculate degradation percentage
        if baseline == 0.0:
            degradation_pct = 0.0
        else:
            degradation_pct = ((current_smape - baseline) / baseline) * 100.0
            if not math.isfinite(degradation_pct):
                degradation_pct = math.copysign(1e300, current_smape - baseline)

        degraded = degradation_pct > threshold
        rounded_degradation = _normalize_zero(round(degradation_pct, 2))

        return {
            "degraded": degraded,
            "current_smape": current_smape,
            "baseline_smape": baseline,
            "degradation_pct": rounded_degradation,
            "threshold_pct": threshold,
        }

    async def get_accuracy_time_series(
        self,
        experiment_id: int,
        days: int = 30,
        model_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Get daily accuracy metrics for the last N days.

        Useful for plotting accuracy trends over time.

        Args:
            experiment_id: Experiment to analyze
            days: Number of days to retrieve (default: 30)
            model_id: Optional filter by model

        Returns:
            List of daily metrics, each containing:
            - date: Date string (YYYY-MM-DD)
            - smape: SMAPE for that day
            - mae: MAE for that day
            - count: Number of predictions on that day
        """
        experiment_id = _validate_positive_int(experiment_id, "experiment_id")
        days = _validate_positive_int(days, "days")
        model_id = _validate_model_id(model_id)

        end_date = datetime.now(UTC).date()
        start_date = end_date - timedelta(days=days - 1)

        time_series: list[dict[str, Any]] = []

        # Calculate metrics for each day
        current_date = start_date
        while current_date <= end_date:
            day_start = datetime.combine(current_date, datetime.min.time(), tzinfo=UTC)
            day_end = datetime.combine(current_date, datetime.max.time(), tzinfo=UTC)

            # Get actuals for this day
            actuals = await self.repo.get_by_time_range(
                experiment_id=experiment_id,
                start_time=day_start,
                end_time=day_end,
                model_id=model_id,
            )

            valid_pairs = [
                pair
                for row in actuals
                if (pair := _extract_finite_pair(row)) is not None
            ]

            if valid_pairs:
                predicted = np.array([p for p, _ in valid_pairs], dtype=np.float64)
                actual = np.array([a for _, a in valid_pairs], dtype=np.float64)
                smape, mae = _compute_smape_mae(predicted, actual)

                time_series.append(
                    {
                        "date": current_date.isoformat(),
                        "smape": smape,
                        "mae": mae,
                        "count": len(valid_pairs),
                    }
                )
            else:
                # No valid data for this day
                time_series.append(
                    {
                        "date": current_date.isoformat(),
                        "smape": None,
                        "mae": None,
                        "count": 0,
                    }
                )

            current_date += timedelta(days=1)

        return time_series

    async def run_daily_accuracy_update(
        self,
        lookback_hours: int = 24,
        degradation_threshold_pct: float = 20.0,
    ) -> dict[str, Any]:
        """Compute rolling accuracy and degradation alerts for recently updated experiments."""
        lookback_hours = _validate_positive_int(lookback_hours, "lookback_hours")
        threshold = _validate_finite_float(
            degradation_threshold_pct, "degradation_threshold_pct"
        )

        now = datetime.now(UTC)
        cutoff = now - timedelta(hours=lookback_hours)
        experiment_ids = await self.repo.list_experiment_ids_since(cutoff)

        processed_count = 0
        experiments_updated: list[int] = []
        degradation_alerts: list[dict[str, Any]] = []

        for experiment_id in experiment_ids:
            if (
                isinstance(experiment_id, bool)
                or not isinstance(experiment_id, int)
                or experiment_id < 1
            ):
                continue

            recent_actuals = await self.repo.get_by_time_range(
                experiment_id=experiment_id,
                start_time=cutoff,
                end_time=now,
            )
            valid_recent = [
                row for row in recent_actuals if _extract_finite_pair(row) is not None
            ]
            if not valid_recent:
                continue

            processed_count += len(valid_recent)
            experiments_updated.append(experiment_id)

            # Compare 7-day rolling accuracy against 30-day baseline
            baseline = await self.calculate_rolling_accuracy(
                experiment_id=experiment_id,
                window_days=30,
            )
            if baseline["count"] > 0 and baseline["smape"] > 0:
                alert = await self.check_degradation_alert(
                    experiment_id=experiment_id,
                    baseline_smape=baseline["smape"],
                    threshold_pct=threshold,
                )
                if alert["degraded"]:
                    degradation_alerts.append({"experiment_id": experiment_id, **alert})
                    await self._notify_degradation(experiment_id, alert)

        return {
            "processed_count": processed_count,
            "experiments_updated": experiments_updated,
            "degradation_alerts": degradation_alerts,
        }

    async def _notify_degradation(
        self,
        experiment_id: int,
        alert: dict[str, Any],
    ) -> None:
        """Evaluate forecast_degradation alert rules for the experiment owner."""
        try:
            res = await self.db.execute(
                select(Experiment).where(Experiment.id == experiment_id)
            )
            exp = res.scalar_one_or_none()
            if not isinstance(exp, Experiment):
                return
            owner_id = exp.created_by
            if isinstance(owner_id, bool) or not isinstance(owner_id, int):
                return
            degradation_pct = float(alert["degradation_pct"])
            current_smape = float(alert["current_smape"])
            baseline_smape = float(alert["baseline_smape"])
            await AlertRuleService.evaluate_and_notify(
                self.db,
                user_id=owner_id,
                rule_type="forecast_degradation",
                metric="degradation_pct",
                value=degradation_pct,
                title=f"Forecast accuracy degraded: {exp.name}",
                body=(
                    f"7-day SMAPE ({current_smape:.2f}%) degraded by "
                    f"{degradation_pct:.1f}% vs 30-day baseline ({baseline_smape:.2f}%)."
                ),
                workspace_id=exp.workspace_id,
                environment_id=exp.environment_id,
                metadata={
                    "experiment_id": experiment_id,
                    "current_smape": current_smape,
                    "baseline_smape": baseline_smape,
                    "degradation_pct": degradation_pct,
                    "href": f"/experiments/{experiment_id}/results",
                },
            )
        except Exception as exc:
            logger.warning(
                "Forecast degradation alert notification skipped for experiment %d: %s",
                experiment_id,
                exc,
            )
