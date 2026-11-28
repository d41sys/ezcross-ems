"""Deterministic LSTM-style forecasting demo.

This module is intentionally a demo adapter, not a trained neural network. It
produces chart-ready values and common forecast-quality KPIs so consumers can
present a forecasting workflow while real model training data is still pending.
"""

from __future__ import annotations

import math
from typing import Any

_DEFAULT_KPIS = ("rmse", "mae", "r2", "mape")
_SUPPORTED_KPIS = set(_DEFAULT_KPIS)
_POINT_COUNT = 96
_DEFAULT_TARGET_COLUMN = "load_kw"


def _actual_load(index: int) -> float:
    hour = index / 4
    morning_peak = 1.35 * math.exp(-((hour - 8.0) ** 2) / 10)
    evening_peak = 1.65 * math.exp(-((hour - 18.5) ** 2) / 8)
    base = 2.4 + 0.35 * math.sin((hour - 6) / 24 * math.tau)
    texture = 0.12 * math.sin(index * 0.9)
    return round(max(0.4, base + morning_peak + evening_peak + texture), 3)


def _forecasted_load(actual: float, index: int) -> float:
    residual = 0.16 * math.sin(index / 5.0) - 0.08 * math.cos(index / 11.0)
    return round(max(0.3, actual + residual), 3)


def _timestamp(index: int) -> str:
    minutes = index * 15
    hour = minutes // 60
    minute = minutes % 60
    return f"{hour:02d}:{minute:02d}"


def _calculate_metrics(
    actual: list[float],
    forecasted: list[float],
) -> dict[str, float]:
    errors = [
        pred - observed
        for pred, observed in zip(forecasted, actual, strict=True)
    ]
    absolute_errors = [abs(error) for error in errors]
    squared_errors = [error * error for error in errors]
    mean_actual = sum(actual) / len(actual)
    total_variance = sum((observed - mean_actual) ** 2 for observed in actual) or 1.0
    residual_variance = sum(squared_errors)

    rmse = math.sqrt(sum(squared_errors) / len(squared_errors))
    mae = sum(absolute_errors) / len(absolute_errors)
    mape = sum(
        abs(error) / max(observed, 0.001)
        for error, observed in zip(errors, actual, strict=True)
    ) / len(actual) * 100
    r2 = 1 - residual_variance / total_variance

    return {
        "rmse": round(rmse, 3),
        "mae": round(mae, 3),
        "r2": round(max(0.0, min(1.0, r2)), 3),
        "mape": round(mape, 2),
    }


def generate_lstm_demo_forecast(
    kpi_ids: list[str] | None = None,
    algorithm_ids: list[str] | None = None,
    target_column: str | None = None,
    covariate_columns: list[str] | None = None,
) -> dict[str, Any]:
    """Return demo results for LSTM-style day-ahead load forecasting."""
    target = target_column or _DEFAULT_TARGET_COLUMN
    covariates = [
        column
        for column in (covariate_columns or [])
        if column and column != target
    ]
    selected_kpis = [
        kpi_id
        for kpi_id in (kpi_ids or list(_DEFAULT_KPIS))
        if kpi_id in _SUPPORTED_KPIS
    ]
    if not selected_kpis:
        selected_kpis = list(_DEFAULT_KPIS)

    actual = [_actual_load(index) for index in range(_POINT_COUNT)]
    forecasted = [
        _forecasted_load(observed, index)
        for index, observed in enumerate(actual)
    ]
    all_metrics = _calculate_metrics(actual, forecasted)
    metrics = {kpi_id: all_metrics[kpi_id] for kpi_id in selected_kpis}
    chart_data = [
        {
            "t": _timestamp(index),
            "forecasted": forecasted[index],
            "actual": actual[index],
        }
        for index in range(_POINT_COUNT)
    ]

    selected_algorithms = list(algorithm_ids or ["lstm"])
    per_algorithm = {
        algorithm_id: {
            "status": "completed",
            "model": "lstm-demo-v1",
            "horizon": "24h",
            "resolution": "15min",
            "targetColumn": target,
            "covariateColumns": covariates,
            "kpis": metrics,
        }
        for algorithm_id in selected_algorithms
    }

    return {
        "metrics": metrics,
        "chartData": chart_data,
        "rawOutput": (
            "Demo LSTM forecasting completed with deterministic synthetic "
            f"day-ahead data for target column '{target}'. "
            f"Covariates: {', '.join(covariates) if covariates else 'none'}. "
            "Replace lstm-demo-v1 with a trained model when historical meter "
            "data is available."
        ),
        "forecastConfig": {
            "targetColumn": target,
            "covariateColumns": covariates,
        },
        "perAlgorithm": per_algorithm,
    }
