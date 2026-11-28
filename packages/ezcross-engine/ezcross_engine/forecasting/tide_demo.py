"""TiDE-style deterministic forecasting demo with multi-day range support.

TiDE (Time-series Dense Encoder) is a linear-attention model that excels at
multi-step day-ahead forecasting.  This module provides a deterministic demo
adapter — no trained model weights required — that produces chart-ready values
and common forecast quality KPIs for any forecast horizon up to 30 days.

When horizon_days > 1 the model is applied day-by-day, which mirrors how a
real TiDE model would be used in production (output_chunk_length = 24 h,
rolled forward each day).
"""

from __future__ import annotations

import math
from typing import Any

_DEFAULT_KPIS = ("rmse", "mae", "r2", "mape")
_SUPPORTED_KPIS = set(_DEFAULT_KPIS)
_HOURS_PER_DAY = 24
_DEFAULT_TARGET_COLUMN = "load_kw"
_MAX_HORIZON_DAYS = 180


# ---------------------------------------------------------------------------
# Synthetic load generation (deterministic, reproducible)
# ---------------------------------------------------------------------------

def _actual_load(hour_of_day: int, day_index: int) -> float:
    """Generate a realistic hourly load value.

    Varies by time-of-day and adds gentle day-to-day variation so multi-day
    plots look natural rather than repeating identically.
    """
    h = float(hour_of_day)
    morning = 1.25 * math.exp(-((h - 8.0) ** 2) / 10)
    evening = 1.55 * math.exp(-((h - 18.5) ** 2) / 8)
    base = 2.3 + 0.30 * math.sin((h - 6) / 24 * math.tau)
    # Gentle day-to-day variation (+/-8 %)
    day_factor = 1.0 + 0.08 * math.sin(day_index * 1.1 + 0.4)
    texture = 0.10 * math.sin(hour_of_day * 0.85 + day_index)
    return round(max(0.4, (base + morning + evening + texture) * day_factor), 3)


def _forecasted_load(actual: float, hour_of_day: int, day_index: int) -> float:
    """Add a small, structured residual to simulate model imperfection."""
    # Residual is slightly correlated with day_index to avoid identical errors
    residual = (
        0.14 * math.sin(hour_of_day / 4.7 + day_index * 0.3)
        - 0.07 * math.cos(hour_of_day / 10.0)
    )
    return round(max(0.3, actual + residual), 3)


def _label(hour_of_day: int, day_index: int, horizon_days: int) -> str:
    """Return a time label.

    Single-day: "HH:00"
    Multi-day:  "D{n+1} HH:00"
    """
    hh = f"{hour_of_day:02d}:00"
    if horizon_days == 1:
        return hh
    return f"D{day_index + 1} {hh}"


# ---------------------------------------------------------------------------
# Metric helpers
# ---------------------------------------------------------------------------

def _calculate_metrics(
    actual: list[float],
    forecasted: list[float],
) -> dict[str, float]:
    errors = [p - o for p, o in zip(forecasted, actual, strict=True)]
    abs_errors = [abs(e) for e in errors]
    sq_errors = [e * e for e in errors]
    mean_actual = sum(actual) / len(actual)
    total_variance = sum((o - mean_actual) ** 2 for o in actual) or 1.0
    residual_variance = sum(sq_errors)

    rmse = math.sqrt(sum(sq_errors) / len(sq_errors))
    mae = sum(abs_errors) / len(abs_errors)
    mape = (
        sum(abs(e) / max(o, 0.001) for e, o in zip(errors, actual, strict=True))
        / len(actual)
        * 100
    )
    r2 = 1 - residual_variance / total_variance

    return {
        "rmse": round(rmse, 3),
        "mae": round(mae, 3),
        "r2": round(max(0.0, min(1.0, r2)), 3),
        "mape": round(mape, 2),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_tide_demo_forecast(
    kpi_ids: list[str] | None = None,
    algorithm_ids: list[str] | None = None,
    target_column: str | None = None,
    covariate_columns: list[str] | None = None,
    horizon_days: int = 1,
) -> dict[str, Any]:
    """Return demo results for TiDE day-ahead load forecasting.

    Args:
        kpi_ids: KPI identifiers to include in metrics output.
        algorithm_ids: Algorithm identifiers to report per-algorithm results for.
        target_column: Name of the column being forecast.
        covariate_columns: Names of input feature columns (informational).
        horizon_days: Number of days to forecast (1–30). Days > 1 are forecast
            sequentially (day-by-day), mirroring a real TiDE rolling deployment.
    """
    days = max(1, min(int(horizon_days), _MAX_HORIZON_DAYS))
    target = target_column or _DEFAULT_TARGET_COLUMN
    covariates = [c for c in (covariate_columns or []) if c and c != target]
    selected_kpis = [k for k in (kpi_ids or list(_DEFAULT_KPIS)) if k in _SUPPORTED_KPIS]
    if not selected_kpis:
        selected_kpis = list(_DEFAULT_KPIS)

    all_actual: list[float] = []
    all_forecasted: list[float] = []
    chart_data: list[dict[str, Any]] = []

    for day in range(days):
        for h in range(_HOURS_PER_DAY):
            actual = _actual_load(h, day)
            forecasted = _forecasted_load(actual, h, day)
            all_actual.append(actual)
            all_forecasted.append(forecasted)
            chart_data.append(
                {
                    "t": _label(h, day, days),
                    "actual": actual,
                    "forecasted": forecasted,
                    "day": day + 1,
                }
            )

    all_metrics = _calculate_metrics(all_actual, all_forecasted)
    metrics = {k: all_metrics[k] for k in selected_kpis}

    selected_algorithms = list(algorithm_ids or ["tide"])
    horizon_label = f"{days}d" if days > 1 else "24h"
    per_algorithm = {
        alg_id: {
            "status": "completed",
            "model": "tide-demo-v1",
            "horizon": horizon_label,
            "resolution": "1h",
            "days": days,
            "targetColumn": target,
            "covariateColumns": covariates,
            "kpis": metrics,
        }
        for alg_id in selected_algorithms
    }

    horizon_desc = (
        f"{days}-day rolling day-by-day" if days > 1 else "single day-ahead"
    )
    return {
        "metrics": metrics,
        "chartData": chart_data,
        "rawOutput": (
            f"Demo TiDE forecasting completed — {horizon_desc} forecast "
            f"({days * _HOURS_PER_DAY} hourly points) for target column '{target}'. "
            f"Covariates: {', '.join(covariates) if covariates else 'none'}. "
            "Replace tide-demo-v1 with a trained TiDE model when historical "
            "meter data is available."
        ),
        "forecastConfig": {
            "targetColumn": target,
            "covariateColumns": covariates,
            "horizonDays": days,
        },
        "perAlgorithm": per_algorithm,
    }
