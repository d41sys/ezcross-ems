"""Tests for asset sizing recommendation functions (Phase 8.2)."""

import pytest

from app.services.calculations.sizing import (
    recommend_battery,
    recommend_ev_chargers,
    recommend_heat_pump,
    recommend_solar_pv,
)


class TestRecommendSolarPv:
    def test_basic_recommendation(self) -> None:
        # 100,000 kWh/yr * 0.8 / 950 ≈ 84.2 kWp
        result = recommend_solar_pv(100_000.0, roof_area_m2=1000.0)
        assert result == pytest.approx(84.2, abs=0.5)

    def test_capped_by_roof_area(self) -> None:
        # Very high demand but tiny roof
        result = recommend_solar_pv(1_000_000.0, roof_area_m2=10.0)
        # max_by_roof = 10 * 0.15 = 1.5 kWp
        assert result == pytest.approx(1.5)

    def test_zero_demand_returns_zero(self) -> None:
        assert recommend_solar_pv(0.0) == 0.0

    def test_negative_demand_returns_zero(self) -> None:
        assert recommend_solar_pv(-100.0) == 0.0

    def test_default_roof_area_caps_large_demand(self) -> None:
        # Default 200 m2 roof → max 30 kWp
        result = recommend_solar_pv(1_000_000.0)
        assert result == pytest.approx(30.0)

    def test_small_demand_not_capped(self) -> None:
        # 10,000 kWh * 0.8 / 950 ≈ 8.4 kWp, well under any roof cap
        result = recommend_solar_pv(10_000.0, roof_area_m2=500.0)
        assert result == pytest.approx(8.4, abs=0.2)


class TestRecommendBattery:
    def test_peak_dominates(self) -> None:
        # peak=100 kW → 2h = 200 kWh; solar=50 kWp → 1.5*50=75; 200 > 75
        result = recommend_battery(100.0, 50.0)
        assert result == pytest.approx(200.0)

    def test_solar_dominates(self) -> None:
        # peak=10 kW → 20 kWh; solar=100 kWp → 150 kWh; 150 > 20
        result = recommend_battery(10.0, 100.0)
        assert result == pytest.approx(150.0)

    def test_equal_gives_larger(self) -> None:
        # peak=50 → 100 kWh; solar=50 → 75 kWh
        result = recommend_battery(50.0, 50.0)
        assert result == pytest.approx(100.0)

    def test_zero_inputs(self) -> None:
        result = recommend_battery(0.0, 0.0)
        assert result == pytest.approx(0.0)


class TestRecommendHeatPump:
    def test_basic_sizing(self) -> None:
        # 90% of 100 kW = 90 kW
        assert recommend_heat_pump(100.0) == pytest.approx(90.0)

    def test_zero_peak_returns_zero(self) -> None:
        assert recommend_heat_pump(0.0) == 0.0

    def test_negative_peak_returns_zero(self) -> None:
        assert recommend_heat_pump(-50.0) == 0.0

    def test_various_values(self) -> None:
        assert recommend_heat_pump(50.0) == pytest.approx(45.0)
        assert recommend_heat_pump(200.0) == pytest.approx(180.0)


class TestRecommendEvChargers:
    def test_office(self) -> None:
        # 1000 m2 / 100 = 10
        assert recommend_ev_chargers(1000.0, "office") == 10

    def test_residential(self) -> None:
        # 1000 m2 / 80 = 12
        assert recommend_ev_chargers(1000.0, "residential") == 12

    def test_retail(self) -> None:
        # 1000 m2 / 200 = 5
        assert recommend_ev_chargers(1000.0, "retail") == 5

    def test_minimum_one_charger(self) -> None:
        # Very small area — must return at least 1
        assert recommend_ev_chargers(10.0, "office") >= 1

    def test_unknown_building_type(self) -> None:
        # Falls back to floor_area_m2 / 150
        result = recommend_ev_chargers(900.0, "museum")
        assert result == 6  # int(900/150)
