"""Statistical baseline tier (Holt-Winters ETS) via statsmodels.

Requires the optional ``[statsmodels]`` extra. Refits on the lookback window
before every forecast block (cheap, deterministic) and converts the in-sample
residual spread into normal quantiles.
"""

from __future__ import annotations

import math
import warnings
from typing import Any

from ezcross_engine.forecasting.catalog import resolve_model_params
from ezcross_engine.forecasting.forecasters.base import (
    ForecastContext,
    ForecastResult,
)

_DAYS_PER_SEASON = {"day": 1, "week": 7}

# Standard-normal inverse CDF coefficients (Acklam) — avoids a scipy dependency.
_A = (
    -3.969683028665376e01,
    2.209460984245205e02,
    -2.759285104469687e02,
    1.383577518672690e02,
    -3.066479806614716e01,
    2.506628277459239e00,
)
_B = (
    -5.447609879822406e01,
    1.615858368580409e02,
    -1.556989798598866e02,
    6.680131188771972e01,
    -1.328068155288572e01,
)
_C = (
    -7.784894002430293e-03,
    -3.223964580411365e-01,
    -2.400758277161838e00,
    -2.549732539343734e00,
    4.374664141464968e00,
    2.938163982698783e00,
)
_D = (
    7.784695709041462e-03,
    3.224671290700398e-01,
    2.445134137142996e00,
    3.754408661907416e00,
)


def _horner(coeffs: tuple[float, ...], x: float) -> float:
    """Evaluate a polynomial with the given coefficients (highest-order first)."""
    result = 0.0
    for coeff in coeffs:
        result = result * x + coeff
    return result


def _norm_ppf(p: float) -> float:
    """Inverse standard-normal CDF (Acklam's rational approximation)."""
    if p <= 0.0:
        return -math.inf
    if p >= 1.0:
        return math.inf
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return _horner(_C, q) / _horner((*_D, 1.0), q)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return _horner(_A, r) * q / _horner((*_B, 1.0), r)
    q = math.sqrt(-2 * math.log(1 - p))
    return -_horner(_C, q) / _horner((*_D, 1.0), q)


def _effective_ets_config(
    params: dict[str, Any],
    train: list[float],
    rows_per_day: int,
) -> dict[str, Any]:
    """Downgrade params the fit window cannot support, recording why."""
    effective = dict(params)
    period = rows_per_day * _DAYS_PER_SEASON[params["seasonal_period"]]
    notes: list[str] = []
    if effective["seasonal"] != "none" and period < 2:
        notes.append("seasonal disabled: one row per season")
        effective["seasonal"] = "none"
    if effective["seasonal"] != "none" and len(train) < 2 * period:
        notes.append(
            f"seasonal disabled: {len(train)} fit rows < two periods ({2 * period})"
        )
        effective["seasonal"] = "none"
    if effective["seasonal"] == "mul" and min(train) <= 0.0:
        notes.append("multiplicative seasonality needs positive values; used additive")
        effective["seasonal"] = "add"
    if notes:
        effective["adjustments"] = notes
    effective["seasonal_period_rows"] = period
    return effective


class ExponentialSmoothingForecaster:
    """Holt-Winters ETS with configurable trend, seasonality and period."""

    name = "ets"
    supports_quantiles = True

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        params = resolve_model_params(self.name, ctx.params)
        point: list[float] = []
        quantiles: dict[float, list[float]] = {
            level: [] for level in ctx.quantile_levels
        }
        effective: dict[str, Any] = dict(params)
        for origin, steps in ctx.blocks():
            train = [float(v) for v in ctx.values[ctx.history_start(origin) : origin]]
            effective = _effective_ets_config(params, train, ctx.rows_per_day)
            seasonal = effective["seasonal"]
            trend = effective["trend"]
            with warnings.catch_warnings():
                # statsmodels emits convergence/frequency warnings on plain
                # arrays; the fit is still valid and deterministic.
                warnings.simplefilter("ignore")
                model = ExponentialSmoothing(
                    train,
                    trend=None if trend == "none" else "add",
                    damped_trend=trend == "add_damped",
                    seasonal=None if seasonal == "none" else seasonal,
                    seasonal_periods=(
                        effective["seasonal_period_rows"] if seasonal != "none" else None
                    ),
                    initialization_method="estimated",
                ).fit()
            block = [round(float(value), 4) for value in model.forecast(steps)]
            point.extend(block)
            if ctx.quantile_levels:
                resid = [float(r) for r in model.resid]
                sigma = math.sqrt(sum(r * r for r in resid) / len(resid)) if resid else 0.0
                for level in ctx.quantile_levels:
                    shift = _norm_ppf(level) * sigma
                    quantiles[level].extend(round(value + shift, 4) for value in block)
        return ForecastResult(
            point=point,
            quantiles=quantiles if ctx.quantile_levels else None,
            effective_params=effective,
        )
