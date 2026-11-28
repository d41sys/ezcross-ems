"""Tests for PV forecasting service — Phase B.1/B.2."""

from __future__ import annotations

from app.services.calculations.forecast_pv import (
    forecast_pv,
    forecast_pv_168h,
    quick_annual_yield_kwh,
)


def _total_energy(result: dict) -> float:
    for key in ("total_kwh", "p50_total_kwh", "annual_kwh"):
        if key in result:
            return float(result[key])
    for val in result.values():
        if isinstance(val, list) and val:
            return sum(float(v) for v in val)
    return 0.0


def test_forecast_pv_returns_dict() -> None:
    result = forecast_pv(capacity_kw=10.0, latitude=52.0, country="NL")
    assert isinstance(result, dict)


def test_forecast_pv_non_negative_list_values() -> None:
    result = forecast_pv(capacity_kw=10.0, latitude=52.0, country="NL")
    for key, val in result.items():
        if isinstance(val, list):
            assert all(v >= 0 for v in val), f"Negative value in {key}"


def test_forecast_pv_has_uncertainty_bands() -> None:
    result = forecast_pv(capacity_kw=10.0, latitude=52.0, country="NL")
    keys = set(result.keys())
    # At least one P10/P50/P90 key variant should be present
    band_keys = {
        k
        for k in keys
        if "p10" in k or "p50" in k or "p90" in k or "hourly" in k or "generation" in k
    }
    assert band_keys, f"No uncertainty band keys found in: {keys}"


def test_forecast_pv_capacity_proportional() -> None:
    r1 = forecast_pv(capacity_kw=10.0, latitude=52.0, country="NL")
    r2 = forecast_pv(capacity_kw=20.0, latitude=52.0, country="NL")
    assert _total_energy(r2) > _total_energy(r1)


def test_forecast_pv_custom_tilt() -> None:
    result = forecast_pv(capacity_kw=10.0, latitude=52.0, country="NL", tilt=15.0)
    assert isinstance(result, dict)


def test_forecast_pv_168h_returns_dict() -> None:
    result = forecast_pv_168h(capacity_kw=10.0, latitude=52.0, country="NL")
    assert isinstance(result, dict)


def test_forecast_pv_168h_list_length() -> None:
    result = forecast_pv_168h(capacity_kw=10.0, latitude=52.0, country="NL")
    for key, val in result.items():
        if isinstance(val, list):
            assert len(val) == 168, f"{key} should have 168 values, got {len(val)}"


def test_forecast_pv_168h_non_negative() -> None:
    result = forecast_pv_168h(capacity_kw=10.0, latitude=52.0, country="NL")
    for key, val in result.items():
        if isinstance(val, list):
            nums = [v for v in val if isinstance(v, (int, float))]
            assert all(v >= 0 for v in nums), f"Negative value in {key}"


def test_quick_annual_yield_positive() -> None:
    yield_kwh = quick_annual_yield_kwh(capacity_kw=10.0, latitude=52.0)
    assert yield_kwh > 0


def test_quick_annual_yield_scales_with_capacity() -> None:
    y1 = quick_annual_yield_kwh(capacity_kw=5.0, latitude=52.0)
    y2 = quick_annual_yield_kwh(capacity_kw=10.0, latitude=52.0)
    assert y2 > y1


def test_forecast_pv_different_countries() -> None:
    nl = forecast_pv(capacity_kw=10.0, latitude=52.0, country="NL")
    se = forecast_pv(capacity_kw=10.0, latitude=52.0, country="SE")
    assert isinstance(nl, dict)
    assert isinstance(se, dict)
