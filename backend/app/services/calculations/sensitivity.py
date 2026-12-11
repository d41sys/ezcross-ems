"""
Sensitivity analysis: vary key parameters and measure KPI impact.
All pure functions.
"""

from __future__ import annotations

import math
from typing import Any, TypedDict

from app.services.calculations.costs import calc_npv

_VARIATIONS: tuple[float, ...] = (-0.30, -0.20, -0.10, 0.0, 0.10, 0.20, 0.30)
_RATE_DELTAS: tuple[float, ...] = (-0.02, -0.01, 0.0, 0.01, 0.02)


class _TornadoEntry(TypedDict):
    parameter: str
    low_npv: float
    high_npv: float
    base_npv: float


def _normalize_zero(value: float) -> float:
    """Normalize -0.0 to 0.0 for deterministic, JSON-safe floats."""
    return 0.0 if value == 0.0 else value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
) -> float:
    """Validate that *value* is a finite non-bool real number meeting bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of finite float range") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    return _normalize_zero(result)


def _require_positive_int(value: Any, name: str) -> int:
    """Validate that *value* is a positive non-bool integer."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive integer, got bool")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"{name} must be a positive integer, got {value!r}")
        result = int(value)
    else:
        raise ValueError(
            f"{name} must be a positive integer, got {type(value).__name__}"
        )
    if result < 1:
        raise ValueError(f"{name} must be >= 1, got {result}")
    try:
        float(result)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of finite float range") from exc
    return result


def _round_npv(value: float) -> float:
    """Round a finite NPV to the nearest euro without -0.0."""
    return _normalize_zero(round(value, 0))


def _scale_finite(base: float, factor: float, name: str) -> float:
    """Scale *base* by *factor* and reject overflow."""
    scaled = base * factor
    if not math.isfinite(scaled):
        raise ValueError(f"{name} overflowed during sensitivity scaling")
    return _normalize_zero(scaled)


def _tornado_span(entry: _TornadoEntry) -> float:
    """Compute finite absolute NPV span for tornado sorting."""
    try:
        return abs(math.fsum([entry["high_npv"], -entry["low_npv"]]))
    except OverflowError as exc:
        raise ValueError("tornado NPV span overflowed finite float range") from exc


def sensitivity_analysis(
    base_capex: float,
    base_annual_revenue: float,
    base_annual_opex: float,
    discount_rate: float = 0.05,
    lifetime_years: int = 20,
) -> dict[str, object]:
    """
    Vary each parameter by +/-20% (and discount rate by +/-2 pp) and measure NPV impact.
    Returns dict with series per parameter, sorted tornado bounds, and rounded base_npv.
    """
    capex = _require_finite_float(base_capex, "base_capex", min_value=0.0)
    revenue = _require_finite_float(base_annual_revenue, "base_annual_revenue")
    opex = _require_finite_float(base_annual_opex, "base_annual_opex", min_value=0.0)
    dr = _require_finite_float(discount_rate, "discount_rate", min_value=0.0)
    lt = _require_positive_int(lifetime_years, "lifetime_years")

    base_npv = calc_npv(capex, revenue, opex, dr, lt)
    rounded_base_npv = _round_npv(base_npv)

    results: dict[str, list[dict[str, float]]] = {}

    # Vary energy price (revenue proxy)
    revenue_series: list[dict[str, float]] = []
    for v in _VARIATIONS:
        varied_revenue = _scale_finite(
            revenue, math.fsum([1.0, v]), "base_annual_revenue"
        )
        npv = calc_npv(capex, varied_revenue, opex, dr, lt)
        revenue_series.append(
            {
                "variation_pct": _normalize_zero(round(v * 100.0, 10)),
                "npv_eur": _round_npv(npv),
            }
        )
    results["energy_price"] = revenue_series

    # Vary CAPEX
    capex_series: list[dict[str, float]] = []
    for v in _VARIATIONS:
        varied_capex = _scale_finite(capex, math.fsum([1.0, v]), "base_capex")
        npv = calc_npv(varied_capex, revenue, opex, dr, lt)
        capex_series.append(
            {
                "variation_pct": _normalize_zero(round(v * 100.0, 10)),
                "npv_eur": _round_npv(npv),
            }
        )
    results["capex"] = capex_series

    # Vary discount rate (add absolute delta of up to +/-2 pp)
    rate_series: list[dict[str, float]] = []
    for delta in _RATE_DELTAS:
        r = max(0.0, math.fsum([dr, delta]))
        npv = calc_npv(capex, revenue, opex, r, lt)
        rate_series.append(
            {
                "variation_pct": _normalize_zero(round(delta * 100.0, 10)),
                "npv_eur": _round_npv(npv),
            }
        )
    results["discount_rate"] = rate_series

    # Tornado: NPV sensitivity range at +/-20% (or full delta bounds for discount_rate)
    tornado: list[_TornadoEntry] = []
    for param, series in results.items():
        low = next(
            (s["npv_eur"] for s in series if abs(s["variation_pct"] + 20.0) < 1.0),
            series[0]["npv_eur"],
        )
        high = next(
            (s["npv_eur"] for s in series if abs(s["variation_pct"] - 20.0) < 1.0),
            series[-1]["npv_eur"],
        )
        tornado.append(
            {
                "parameter": param,
                "low_npv": low,
                "high_npv": high,
                "base_npv": rounded_base_npv,
            }
        )
    tornado.sort(key=_tornado_span, reverse=True)

    return {"series": results, "tornado": tornado, "base_npv": rounded_base_npv}
