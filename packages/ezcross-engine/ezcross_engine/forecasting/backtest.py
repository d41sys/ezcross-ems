"""Rolling-origin (expanding-window) backtesting.

Re-anchors the forecast origin across history, predicts ``horizon`` steps
from each origin, and scores every fold. Mirrors Darts'
``historical_forecasts`` semantics while reusing the same ``Forecaster``
protocol, so baseline and registry-loaded models behave identically.

Two origin schedules are supported:

* ``windows`` set → exactly that many folds (when history allows), the last
  one ending at the series end and earlier ones ``stride`` rows apart;
* otherwise → origins from ``start`` forward every ``stride`` rows.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from ezcross_engine.forecasting.forecasters import (
    ForecastContext,
    Forecaster,
)
from ezcross_engine.forecasting.metrics import point_metrics, probabilistic_metrics


def _aggregate(fold_metrics: list[dict[str, float]]) -> dict[str, dict[str, float]]:
    """Mean ± std of each metric across folds."""
    if not fold_metrics:
        return {}
    keys = {key for fold in fold_metrics for key in fold}
    aggregate: dict[str, dict[str, float]] = {}
    for key in sorted(keys):
        values = [fold[key] for fold in fold_metrics if key in fold]
        if not values:
            continue
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        aggregate[key] = {"mean": round(mean, 4), "std": round(variance**0.5, 4)}
    return aggregate


def historical_forecasts(
    *,
    forecaster: Forecaster,
    values: list[float],
    rows_per_day: int,
    resolution_minutes: int,
    horizon: int,
    stride: int,
    start: int | None = None,
    model_horizon_steps: int | None = None,
    quantile_levels: tuple[float, ...] = (),
    timestamps: list[str] | None = None,
    max_folds: int = 60,
    windows: int | None = None,
    params: Mapping[str, Any] | None = None,
    lookback_rows: int | None = None,
    covariates: dict[str, tuple[float, ...]] | None = None,
    issued_covariates: dict[str, tuple[float, ...]] | None = None,
) -> dict[str, Any]:
    """Score a forecaster over an expanding-window backtest.

    Args:
        forecaster: Any object conforming to the Forecaster protocol.
        values: Full target series at native cadence.
        rows_per_day: Rows per calendar day (seasonal period).
        resolution_minutes: Minutes per step.
        horizon: Steps to forecast from each origin.
        stride: Step between consecutive fold origins.
        start: First origin index (default: one season after the first day).
        model_horizon_steps: Max single-shot horizon for the model.
        quantile_levels: Optional quantile levels for probabilistic scoring.
        timestamps: Optional ISO timestamps aligned with ``values`` for labels.
        max_folds: Hard cap on folds (logged truncation guard).
        windows: Number of trailing folds; overrides the forward schedule.
        params: Model parameters forwarded to every fold context.
        lookback_rows: Training-window rows forwarded to every fold context.
        covariates: Full-length covariate arrays forwarded to every fold.
        issued_covariates: Per covariate, the forecast available at each issue
            time; folds it does not fully cover are skipped (``truncated``).

    Returns:
        Dict with ``mode``, ``stride``, ``horizon``, ``folds`` count,
        ``perFold`` list and ``aggregate`` mean/std metrics.
    """
    if horizon <= 0 or stride <= 0:
        raise ValueError("horizon and stride must be positive")
    if start is not None and start <= 0:
        raise ValueError(
            "start must be positive: a fold needs history before its origin"
        )

    first_origin = start if start is not None else max(rows_per_day, 1)
    last_origin = len(values) - 1  # need at least one actual after the origin
    model_horizon = model_horizon_steps or horizon

    truncated = False
    if windows is not None:
        if windows <= 0:
            raise ValueError("windows must be positive")
        final_origin = len(values) - horizon
        origins = [
            final_origin - k * stride
            for k in range(min(windows, max_folds))
            if final_origin - k * stride >= first_origin
        ][::-1]
        truncated = len(origins) < windows
    else:
        origins = list(range(first_origin, last_origin + 1, stride))
        if len(origins) > max_folds:
            origins = origins[:max_folds]
            truncated = True

    per_fold: list[dict[str, Any]] = []
    fold_metrics: list[dict[str, float]] = []
    for origin in origins:
        steps = min(horizon, len(values) - origin)
        if steps <= 0:
            break
        # Issued columns may cover only the forecast period; a fold without a
        # published forecast for every row it scores is skipped rather than
        # scored on observed weather.
        if any(
            math.isnan(issued[row])
            for issued in (issued_covariates or {}).values()
            for row in range(origin, origin + steps)
        ):
            truncated = True
            continue
        # One issue per fold: rolling model_horizon blocks inside it would
        # re-anchor on actuals observed after the fold's origin.
        ctx = ForecastContext(
            values=tuple(values),
            train_rows=origin,
            rows_per_day=rows_per_day,
            horizon=steps,
            resolution_minutes=resolution_minutes,
            model_horizon_steps=model_horizon,
            covariates=dict(covariates or {}),
            quantile_levels=quantile_levels,
            params=dict(params or {}),
            lookback_rows=lookback_rows,
            windows=((origin, steps),),
            issued_covariates=dict(issued_covariates or {}),
        )
        result = forecaster.predict(ctx)
        actual = values[origin : origin + steps]
        metrics = point_metrics(actual, result.point)
        if result.quantiles:
            metrics.update(probabilistic_metrics(actual, result.quantiles))
        fold_metrics.append(metrics)
        per_fold.append(
            {
                "foldIndex": len(per_fold),
                "originIndex": origin,
                "originTimestamp": (
                    timestamps[origin]
                    if timestamps is not None and origin < len(timestamps)
                    else None
                ),
                "steps": steps,
                "metrics": metrics,
            }
        )

    return {
        "mode": "expanding",
        "stride": stride,
        "horizon": horizon,
        "folds": len(per_fold),
        "requestedWindows": windows,
        "truncated": truncated,
        "perFold": per_fold,
        "aggregate": _aggregate(fold_metrics),
    }
