"""Seasonal-naive baseline forecaster.

This is the always-available, zero-dependency tier and the fallback when a
selected algorithm has no usable model artifact. Each step repeats the most
recent same-slot value observed before its forecast origin: the day before
by default, the week before with ``season="week"``. Quantiles (when
requested) come from empirical residual bands at the same season lag.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import SupportsFloat, SupportsIndex

from ezcross_engine.forecasting.catalog import resolve_model_params
from ezcross_engine.forecasting.forecasters.base import (
    ForecastContext,
    ForecastResult,
)
from ezcross_engine.forecasting.forecasters.residual_bands import (
    residual_quantile_bands,
)

_DAYS_PER_SEASON = {"day": 1, "week": 7}


def _is_bool(value: object) -> bool:
    if isinstance(value, bool):
        return True
    dtype = getattr(value, "dtype", None)
    return getattr(dtype, "kind", None) == "b"


def _validate_int(value: object, *, name: str, minimum: int) -> int:
    if _is_bool(value) or not isinstance(value, SupportsIndex):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    result = int(value)
    if result < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {result}")
    return result


def _validate_values(values: Sequence[float]) -> list[float]:
    if not values:
        raise ValueError("values must not be empty")
    cleaned: list[float] = []
    for item in values:
        if _is_bool(item) or not isinstance(item, SupportsFloat):
            raise ValueError(f"values must contain finite real numbers, got {item!r}")
        val = float(item)
        if not math.isfinite(val):
            raise ValueError(f"values must contain finite numbers, got {item!r}")
        cleaned.append(val)
    return cleaned


def _validated_blocks(ctx: ForecastContext, total_values: int) -> list[tuple[int, int]]:
    raw_blocks: Sequence[tuple[object, object]]
    if ctx.windows:
        raw_blocks = ctx.windows
    else:
        _validate_int(ctx.horizon, name="horizon", minimum=1)
        _validate_int(ctx.model_horizon_steps, name="model_horizon_steps", minimum=0)
        raw_blocks = list(ctx.blocks())
    blocks: list[tuple[int, int]] = []
    for origin_raw, steps_raw in raw_blocks:
        origin = _validate_int(origin_raw, name="window origin", minimum=0)
        steps = _validate_int(steps_raw, name="window steps", minimum=1)
        if origin > total_values:
            raise ValueError(
                f"window origin ({origin}) exceeds values length ({total_values})"
            )
        blocks.append((origin, steps))
    return blocks


def _block_seasonal_point(ctx: ForecastContext, season_rows: int) -> list[float]:
    """Seasonal-naive point forecast issued block-by-block.

    Each step repeats the most recent same-slot value observed *before* its
    block origin, so no block ever sees its own actuals (nor anything after
    its issue time). Positions without a reference take the fit-window mean.
    """
    season = _validate_int(season_rows, name="season_rows", minimum=1)
    clean_values = _validate_values(ctx.values)
    train_rows = _validate_int(ctx.train_rows, name="train_rows", minimum=1)
    if train_rows > len(clean_values):
        raise ValueError(
            f"train_rows ({train_rows}) exceeds values length ({len(clean_values)})"
        )
    if ctx.lookback_rows is not None:
        _validate_int(ctx.lookback_rows, name="lookback_rows", minimum=0)
    history = clean_values[ctx.history_start() : train_rows]
    fallback = round(math.fsum(v / len(history) for v in history), 4)
    blocks = _validated_blocks(ctx, len(clean_values))
    point: list[float] = []
    for origin, steps in blocks:
        for row in range(origin, origin + steps):
            index = row - season * ((row - origin) // season + 1)
            point.append(round(clean_values[index], 4) if index >= 0 else fallback)
    return point


class SeasonalNaiveForecaster:
    """Repeat-last-season baseline conforming to the ``Forecaster`` protocol."""

    name = "seasonal_naive"
    supports_quantiles = True

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        rows_per_day = _validate_int(ctx.rows_per_day, name="rows_per_day", minimum=1)
        if "season" in ctx.params and ctx.params["season"] is not None:
            raw_season = ctx.params["season"]
            if not isinstance(raw_season, str) or raw_season not in _DAYS_PER_SEASON:
                raise ValueError(
                    f"Unsupported season {raw_season!r}; "
                    f"expected one of {sorted(_DAYS_PER_SEASON)}"
                )
        params = resolve_model_params(self.name, ctx.params)
        season_rows = rows_per_day * _DAYS_PER_SEASON[params["season"]]
        point = _block_seasonal_point(ctx, season_rows)
        quantiles = (
            residual_quantile_bands(
                values=ctx.values,
                point=point,
                rows=ctx.output_rows(),
                train_rows=ctx.train_rows,
                rows_per_day=rows_per_day,
                quantile_levels=ctx.quantile_levels,
                season_rows=season_rows,
                history_start=ctx.history_start(),
            )
            if ctx.quantile_levels
            else None
        )
        return ForecastResult(point=point, quantiles=quantiles, effective_params=params)
