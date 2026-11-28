"""Tests for demand forecasting service — Phase B.3/B.4."""

from __future__ import annotations

from app.services.calculations.forecast_demand import (
    forecast_demand_24h,
    forecast_demand_degree_day,
)

_TEMPS_24H = [10.0] * 24
_TEMPS_8760 = [10.0] * 8760


def _total(result: dict) -> float:
    for key, val in result.items():
        if isinstance(val, list) and val:
            return sum(float(v) for v in val if isinstance(v, (int, float)))
    return sum(v for v in result.values() if isinstance(v, (int, float)))


def test_forecast_demand_24h_returns_dict() -> None:
    result = forecast_demand_24h(
        building_type="RESIDENTIAL",
        floor_area_m2=200.0,
        country="NL",
        forecast_temps=_TEMPS_24H,
    )
    assert isinstance(result, dict)


def test_forecast_demand_24h_list_length() -> None:
    result = forecast_demand_24h(
        building_type="RESIDENTIAL",
        floor_area_m2=200.0,
        country="NL",
        forecast_temps=_TEMPS_24H,
    )
    for key, val in result.items():
        if isinstance(val, list):
            assert len(val) == 24, f"{key} should have 24 values"


def test_forecast_demand_24h_non_negative() -> None:
    result = forecast_demand_24h(
        building_type="OFFICE",
        floor_area_m2=500.0,
        country="NL",
        forecast_temps=_TEMPS_24H,
    )
    for key, val in result.items():
        if isinstance(val, list):
            assert all(v >= 0 for v in val), f"Negative demand in {key}"


def test_forecast_demand_24h_larger_area_more_demand() -> None:
    small = forecast_demand_24h("RESIDENTIAL", 100.0, "NL", _TEMPS_24H)
    large = forecast_demand_24h("RESIDENTIAL", 500.0, "NL", _TEMPS_24H)
    assert _total(large) > _total(small)


def test_forecast_demand_24h_building_types_differ() -> None:
    res = forecast_demand_24h("RESIDENTIAL", 200.0, "NL", _TEMPS_24H)
    off = forecast_demand_24h("OFFICE", 200.0, "NL", _TEMPS_24H)
    assert res != off


def test_forecast_demand_24h_weekend_valid() -> None:
    result = forecast_demand_24h("OFFICE", 200.0, "NL", _TEMPS_24H, day_of_week=6)
    assert isinstance(result, dict)


def test_forecast_demand_24h_nl_valid() -> None:
    result = forecast_demand_24h("RESIDENTIAL", 200.0, "NL", _TEMPS_24H)
    assert _total(result) > 0


def test_forecast_demand_24h_se_valid() -> None:
    result = forecast_demand_24h("RESIDENTIAL", 200.0, "SE", _TEMPS_24H)
    assert isinstance(result, dict)


def test_forecast_demand_degree_day_returns_dict() -> None:
    result = forecast_demand_degree_day(
        building_type="RESIDENTIAL",
        floor_area_m2=150.0,
        country="NL",
        hourly_temps=_TEMPS_8760,
    )
    assert isinstance(result, dict)


def test_forecast_demand_degree_day_non_negative() -> None:
    result = forecast_demand_degree_day(
        building_type="RESIDENTIAL",
        floor_area_m2=150.0,
        country="NL",
        hourly_temps=_TEMPS_8760,
    )
    for key, val in result.items():
        if isinstance(val, list):
            assert all(v >= 0 for v in val), f"Negative value in {key}"


def test_forecast_demand_degree_day_larger_area() -> None:
    small = forecast_demand_degree_day("RESIDENTIAL", 100.0, "NL", _TEMPS_8760)
    large = forecast_demand_degree_day("RESIDENTIAL", 500.0, "NL", _TEMPS_8760)
    assert _total(large) > _total(small)
