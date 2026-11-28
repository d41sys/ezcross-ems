"""Example forecasting model: mean of the same slot over the last N days.

Shows the full forecasting plug-in contract of ``ezcross-engine``:

* ``RECENT_MEAN_SPEC`` — the catalog entry (id, parameters with bounds,
  lookback bounds); this is what the UI renders and what clamps user input.
* ``RecentMeanForecaster`` — the ``Forecaster`` protocol implementation.

Guide: docs/guides/algorithm-integration.md (section "Forecasting model").
"""

from __future__ import annotations

from ezcross_engine.forecasting.catalog import (
    LookbackSpec,
    ModelSpec,
    ParamSpec,
    resolve_model_params,
)
from ezcross_engine.forecasting.forecasters import ForecastContext, ForecastResult

MODEL_ID = "recent_mean"

RECENT_MEAN_SPEC = ModelSpec(
    id=MODEL_ID,
    name="Recent same-slot mean",
    description=(
        "Averages the same time of day over the last N days observed before "
        "each forecast is issued."
    ),
    supports_quantiles=False,
    params=(
        ParamSpec(
            key="window_days",
            label="Window (days)",
            type="int",
            default=3,
            min=1,
            max=14,
            step=1,
            description="How many previous days are averaged.",
        ),
    ),
    lookback=LookbackSpec(default_days=14, min_days=2, max_days=90),
)


class RecentMeanForecaster:
    """Deterministic, stateless, point-only forecaster."""

    name = MODEL_ID
    supports_quantiles = False

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        window = resolve_model_params(self.name, ctx.params)["window_days"]
        rows_per_day = ctx.rows_per_day
        point: list[float] = []
        for origin, steps in ctx.blocks():
            first = ctx.history_start(origin)
            history = ctx.values[first:origin]
            if not history:
                raise ValueError(f"{self.name}: no history before row {origin}")
            fallback = sum(history) / len(history)
            for row in range(origin, origin + steps):
                # First whole-day lag that lands before the issue time: a
                # forecast must never read rows at or after its origin.
                first_lag = (row - origin) // rows_per_day + 1
                refs = [
                    ctx.values[index]
                    for lag in range(first_lag, first_lag + window)
                    if (index := row - lag * rows_per_day) >= first
                ]
                point.append(round(sum(refs) / len(refs) if refs else fallback, 4))
        return ForecastResult(point=point, effective_params={"window_days": window})
