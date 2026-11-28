"""Forecaster protocol shared by baseline and registry-loaded models.

The contract is deliberately shaped around the dataset-backed validation
workflow: a forecaster receives the full target history plus the forecast
schedule (``blocks``) and returns a point forecast (and optional quantile
fan) with one value per scheduled row, blocks concatenated in order.

Inference-only / fit-on-history boundary
----------------------------------------
- Baseline forecasters (seasonal-naive, ETS/ARIMA, quantile-GBM) may *fit*
  on the in-memory train slice at request time. That fit is cheap,
  deterministic and seeded — it is "fit on history", not model training.
- Registry-loaded deep-learning artifacts (Darts/PyTorch) are strictly
  inference: they only call ``.predict``; they never ``.fit``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# Quantile levels carried through the workflow as floats in (0, 1).
QuantileLevels = tuple[float, ...]


@dataclass(frozen=True)
class ForecastContext:
    """Immutable inputs handed to a forecaster for one validation run.

    Attributes:
        values: Full target series (train + validation), native cadence.
        train_rows: Rows a forecaster may fit on: everything before the first
            forecast origin.
        rows_per_day: Inferred rows per calendar day (resolution).
        horizon: Number of rows the forecaster must produce (the sum of the
            block lengths).
        resolution_minutes: Minutes per step.
        model_horizon_steps: Max single-shot horizon for the selected model;
            without ``windows`` forecasters roll forward block-by-block when
            ``horizon`` exceeds it.
        covariates: Full-length covariate arrays keyed by column/role name;
            longer than ``values`` when windows run past the end of the data.
            IMPORTANT: These should be SCALED if the model expects scaled inputs.
            Order preserved via dict (Python 3.7+) or OrderedDict.
        future_covariates: Names of covariates that are known over the
            forecast window (e.g. weather). Subset of ``covariates`` keys.
        quantile_levels: Requested quantiles; empty tuple → point only.
        covariate_order: Explicit order for covariate columns. When present,
            darts_adapter uses this to construct the covariate DataFrame.
        start_timestamp: Real ISO timestamp of the first row. When present,
            darts_adapter anchors the TimeSeries datetime index here instead of
            a fabricated start, so any datetime ``add_encoders`` on the model
            see the same calendar features as during training.
        params: Model parameters (validated by the forecaster against the
            catalog spec; unknown keys are ignored).
        lookback_rows: Fit only on the most recent ``lookback_rows`` rows
            before each forecast origin. ``None`` → all available history.
        windows: Explicit ``(origin, steps)`` forecast issues, replacing the
            back-to-back schedule. They may overlap and may run past the end
            of ``values``; each one may only use rows before its origin.
        issued_covariates: Per covariate, the forecast values that were
            available before each issue time (same length as ``covariates``;
            e.g. a weather forecast issued at least the horizon before its valid
            time). Forecasters read covariates through ``window_covariates``.
    """

    values: tuple[float, ...]
    train_rows: int
    rows_per_day: int
    horizon: int
    resolution_minutes: int
    model_horizon_steps: int
    covariates: dict[str, tuple[float, ...]] = field(default_factory=dict)
    future_covariates: tuple[str, ...] = ()
    quantile_levels: QuantileLevels = ()
    covariate_order: tuple[str, ...] = ()
    start_timestamp: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    lookback_rows: int | None = None
    windows: tuple[tuple[int, int], ...] = ()
    issued_covariates: dict[str, tuple[float, ...]] = field(default_factory=dict)

    def window_covariates(self, origin: int) -> dict[str, tuple[float, ...]]:
        """Covariates as known when the forecast from ``origin`` is issued.

        Rows before ``origin`` hold the observed values (``covariates``); rows
        from ``origin`` on hold the forecast that was available at issue time
        (``issued_covariates``), for every covariate that has one. Without
        ``issued_covariates`` this is ``covariates`` unchanged, i.e. future rows
        use observed weather.
        """
        if not self.issued_covariates:
            return self.covariates
        merged = dict(self.covariates)
        for name, issued in self.issued_covariates.items():
            observed = self.covariates.get(name)
            if observed is None:
                continue
            merged[name] = observed[:origin] + issued[origin:]
        return merged

    def history_start(self, origin: int | None = None) -> int:
        """First row a forecaster may fit on for a forecast from ``origin``."""
        end = self.train_rows if origin is None else origin
        if not self.lookback_rows or self.lookback_rows <= 0:
            return 0
        return max(0, end - self.lookback_rows)

    def blocks(self) -> Iterator[tuple[int, int]]:
        """Yield ``(origin, steps)`` forecast blocks covering the horizon.

        ``windows`` when set; otherwise forecasts are issued
        ``model_horizon_steps`` at a time and each later block re-anchors on
        observed history (Darts ``historical_forecasts`` semantics), so a
        24-step model is scored as a rolling day-ahead forecast across a
        multi-day validation window.
        """
        if self.windows:
            yield from self.windows
            return
        block = max(1, int(self.model_horizon_steps or self.horizon))
        end = self.train_rows + self.horizon
        origin = self.train_rows
        while origin < end:
            steps = min(block, end - origin)
            yield origin, steps
            origin += steps

    def output_rows(self) -> list[int]:
        """Row index of every forecast value, in output order."""
        return [origin + step for origin, steps in self.blocks() for step in range(steps)]


@dataclass(frozen=True)
class ForecastResult:
    """Forecaster output for the validation window.

    ``point`` has length ``horizon``. ``quantiles`` (when present) maps each
    requested level to a list of the same length. ``None`` means point-only.
    ``fallback_triggered`` signals when the forecaster fell back to a baseline
    method (e.g. seasonal-naive) instead of running the requested model.
    """

    point: list[float]
    quantiles: dict[float, list[float]] | None = None
    fallback_triggered: bool = False
    fallback_reason: str | None = None
    effective_params: dict[str, Any] | None = None


@runtime_checkable
class Forecaster(Protocol):
    """Common interface for every forecasting tier."""

    name: str
    supports_quantiles: bool

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        """Return the validation-window forecast for ``ctx``."""
        ...
