"""Seasonal-naive baseline forecaster.

This is the always-available, zero-dependency tier and the fallback when a
selected algorithm has no usable model artifact. Each step repeats the most
recent same-slot value observed before its forecast origin: the day before
by default, the week before with ``season="week"``. Quantiles (when
requested) come from empirical residual bands at the same season lag.
"""

from __future__ import annotations

from ezcross_engine.forecasting.catalog import resolve_model_params
from ezcross_engine.forecasting.forecasters.base import (
    ForecastContext,
    ForecastResult,
)
from ezcross_engine.forecasting.forecasters.residual_bands import (
    residual_quantile_bands,
)

_DAYS_PER_SEASON = {"day": 1, "week": 7}


def _block_seasonal_point(ctx: ForecastContext, season_rows: int) -> list[float]:
    """Seasonal-naive point forecast issued block-by-block.

    Each step repeats the most recent same-slot value observed *before* its
    block origin, so no block ever sees its own actuals (nor anything after
    its issue time). Positions without a reference take the fit-window mean.
    """
    history = ctx.values[ctx.history_start() : ctx.train_rows]
    fallback = round(sum(history) / len(history), 4)
    point: list[float] = []
    for origin, steps in ctx.blocks():
        for row in range(origin, origin + steps):
            index = row - season_rows * ((row - origin) // season_rows + 1)
            point.append(round(ctx.values[index], 4) if index >= 0 else fallback)
    return point


class SeasonalNaiveForecaster:
    """Repeat-last-season baseline conforming to the ``Forecaster`` protocol."""

    name = "seasonal_naive"
    supports_quantiles = True

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        params = resolve_model_params(self.name, ctx.params)
        season_rows = ctx.rows_per_day * _DAYS_PER_SEASON[params["season"]]
        point = _block_seasonal_point(ctx, season_rows)
        quantiles = (
            residual_quantile_bands(
                values=ctx.values,
                point=point,
                rows=ctx.output_rows(),
                train_rows=ctx.train_rows,
                rows_per_day=ctx.rows_per_day,
                quantile_levels=ctx.quantile_levels,
                season_rows=season_rows,
                history_start=ctx.history_start(),
            )
            if ctx.quantile_levels
            else None
        )
        return ForecastResult(
            point=point, quantiles=quantiles, effective_params=params
        )
