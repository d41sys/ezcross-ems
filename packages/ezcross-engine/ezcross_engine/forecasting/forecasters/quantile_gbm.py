"""Gradient-boosted quantile baseline tier via LightGBM.

Requires the optional ``[lgbm]`` extra. Trains one quantile regressor per
requested level on lag + calendar + covariate features built from the
``ForecastContext``. Deterministic (fixed seed, single thread).

The models are fit once on the training split, restricted to the most recent
``lookback_rows`` (the training window). Forecasts are issued block-by-block:
inside a block the lag-1 feature is recursive (own predictions), and each new
block re-anchors on observed history, mirroring Darts'
``historical_forecasts(retrain=False)``.
"""

from __future__ import annotations

from ezcross_engine.forecasting.catalog import resolve_model_params
from ezcross_engine.forecasting.forecasters.base import (
    ForecastContext,
    ForecastResult,
)

_SEED = 42
# Deepest lag feature (two days); rows before it cannot form a training sample.
_MAX_LAG_DAYS = 2


def _feature_row(
    values: list[float],
    covariates: dict[str, tuple[float, ...]],
    index: int,
    rows_per_day: int,
) -> list[float]:
    """Build lag + calendar + covariate features for one position."""
    features: list[float] = [
        values[index - 1],
        values[index - rows_per_day],
        values[index - 2 * rows_per_day] if index >= 2 * rows_per_day else values[0],
        float(index % rows_per_day),
        float((index // rows_per_day) % 7),
    ]
    for name in sorted(covariates):
        series = covariates[name]
        features.append(float(series[index]) if index < len(series) else 0.0)
    return features


class QuantileGBMForecaster:
    """LightGBM quantile-regression forecaster."""

    name = "quantile_gbm"
    supports_quantiles = True

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        import lightgbm as lgb
        import numpy as np

        params = resolve_model_params(self.name, ctx.params)
        values = [float(v) for v in ctx.values]
        start = max(_MAX_LAG_DAYS * ctx.rows_per_day, ctx.history_start())
        train_x: list[list[float]] = []
        train_y: list[float] = []
        for index in range(start, ctx.train_rows):
            train_x.append(
                _feature_row(values, ctx.covariates, index, ctx.rows_per_day)
            )
            train_y.append(values[index])

        if len(train_y) < ctx.rows_per_day:
            # Not enough history to learn — defer to seasonal-naive shape.
            from ezcross_engine.forecasting.forecasters.seasonal_naive import (
                SeasonalNaiveForecaster,
            )

            fallback = SeasonalNaiveForecaster().predict(ctx)
            return ForecastResult(
                point=fallback.point,
                quantiles=fallback.quantiles,
                fallback_triggered=True,
                fallback_reason=(
                    f"LightGBM needs at least {ctx.rows_per_day} training rows after "
                    f"the {_MAX_LAG_DAYS}-day lag warm-up; found {len(train_y)}. "
                    "Ran seasonal-naive instead."
                ),
                effective_params=fallback.effective_params,
            )

        x_arr = np.asarray(train_x, dtype=float)
        y_arr = np.asarray(train_y, dtype=float)
        levels = ctx.quantile_levels or (0.5,)

        models: dict[float, lgb.Booster] = {}
        for level in levels:
            # Native API: the sklearn wrapper would add a scikit-learn
            # dependency for no benefit.
            models[level] = lgb.train(
                {
                    "objective": "quantile",
                    "alpha": level,
                    "learning_rate": params["learning_rate"],
                    "num_leaves": params["num_leaves"],
                    "min_data_in_leaf": params["min_child_samples"],
                    "seed": _SEED,
                    "deterministic": True,
                    "num_threads": 1,
                    "verbose": -1,
                },
                lgb.Dataset(x_arr, label=y_arr),
                num_boost_round=params["n_estimators"],
            )

        # Block-recursive forecast: lags inside a block use the median path,
        # lags before the block origin use observed values.
        point: list[float] = []
        bands: dict[float, list[float]] = {level: [] for level in levels}
        for origin, steps in ctx.blocks():
            working = values[:origin]
            covariates = ctx.window_covariates(origin)
            for offset in range(steps):
                index = origin + offset
                row = np.asarray(
                    [_feature_row(working, covariates, index, ctx.rows_per_day)],
                    dtype=float,
                )
                preds = {
                    level: float(models[level].predict(row)[0]) for level in levels
                }
                median = preds.get(0.5, sum(preds.values()) / len(preds))
                point.append(round(median, 4))
                working.append(median)
                for level in levels:
                    bands[level].append(round(preds[level], 4))

        # Enforce non-crossing quantiles per step.
        ordered = sorted(levels)
        for offset in range(ctx.horizon):
            running = float("-inf")
            for level in ordered:
                running = max(running, bands[level][offset])
                bands[level][offset] = round(running, 4)

        quantiles = (
            {level: bands[level] for level in ctx.quantile_levels}
            if ctx.quantile_levels
            else None
        )
        return ForecastResult(
            point=point,
            quantiles=quantiles,
            effective_params={**params, "training_rows": len(train_y)},
        )
