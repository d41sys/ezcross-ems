"""Tests for CAPEX/OPEX cost calculation functions (Phase 8.1)."""

import pytest

from app.services.calculations.costs import (
    calc_annual_opex,
    calc_capex,
    calc_lcoe,
    calc_npv,
    calc_simple_payback,
)


class TestCalcCapex:
    def test_solar_pv_100kw(self) -> None:
        assert calc_capex("solar_pv", 100.0) == pytest.approx(90_000.0)

    def test_battery_50kwh(self) -> None:
        assert calc_capex("battery", 50.0) == pytest.approx(20_000.0)

    def test_heat_pump_200kw(self) -> None:
        assert calc_capex("heat_pump", 200.0) == pytest.approx(160_000.0)

    def test_ev_charger_10kw(self) -> None:
        assert calc_capex("ev_charger", 10.0) == pytest.approx(20_000.0)

    def test_unknown_type_falls_back_to_default(self) -> None:
        # Unknown type uses 1000 EUR/kW default
        assert calc_capex("unknown_type", 10.0) == pytest.approx(10_000.0)

    def test_zero_capacity(self) -> None:
        assert calc_capex("solar_pv", 0.0) == pytest.approx(0.0)

    def test_uppercase_enum_style(self) -> None:
        """AssetType enum values like SOLAR_PV should work."""
        assert calc_capex("SOLAR_PV", 100.0) == pytest.approx(90_000.0)

    def test_chp(self) -> None:
        assert calc_capex("chp", 100.0) == pytest.approx(120_000.0)

    def test_boiler(self) -> None:
        assert calc_capex("boiler", 100.0) == pytest.approx(15_000.0)


class TestCalcAnnualOpex:
    def test_solar_pv(self) -> None:
        # 900 EUR/kW * 100 kW * 0.015 = 1350
        assert calc_annual_opex("solar_pv", 100.0) == pytest.approx(1_350.0)

    def test_chp_high_opex(self) -> None:
        # 1200 * 100 * 0.04 = 4800
        assert calc_annual_opex("chp", 100.0) == pytest.approx(4_800.0)

    def test_zero_capacity(self) -> None:
        assert calc_annual_opex("heat_pump", 0.0) == pytest.approx(0.0)

    def test_ev_charger(self) -> None:
        # 2000 * 10 * 0.02 = 400
        assert calc_annual_opex("ev_charger", 10.0) == pytest.approx(400.0)


class TestCalcLcoe:
    def test_solar_pv_reasonable_range(self) -> None:
        # 100 kW, 20% capacity factor → 100 * 8760 * 0.2 = 175,200 kWh/yr
        lcoe = calc_lcoe("solar_pv", 100.0, 175_200.0, discount_rate=0.05)
        # Expect somewhere between 0.02 and 0.10 EUR/kWh
        assert 0.02 < lcoe < 0.10

    def test_zero_energy_returns_zero(self) -> None:
        assert calc_lcoe("solar_pv", 100.0, 0.0) == 0.0

    def test_negative_energy_returns_zero(self) -> None:
        assert calc_lcoe("solar_pv", 100.0, -100.0) == 0.0

    def test_zero_discount_rate(self) -> None:
        lcoe = calc_lcoe("solar_pv", 100.0, 100_000.0, discount_rate=0.0)
        assert lcoe > 0.0

    def test_higher_discount_rate_decreases_lcoe(self) -> None:
        # Higher discount rate discounts future OPEX more heavily,
        # reducing total present-value cost and therefore LCOE.
        lcoe_low = calc_lcoe("solar_pv", 100.0, 100_000.0, discount_rate=0.02)
        lcoe_high = calc_lcoe("solar_pv", 100.0, 100_000.0, discount_rate=0.10)
        assert lcoe_high < lcoe_low


class TestCalcNpv:
    def test_profitable_project(self) -> None:
        # 50k CAPEX, 10k revenue/yr, 2k opex/yr, 5% discount, 20yr
        npv = calc_npv(50_000, 10_000, 2_000, 0.05, 20)
        assert npv > 0

    def test_negative_when_costs_exceed_revenue(self) -> None:
        npv = calc_npv(500_000, 1_000, 2_000, 0.05, 20)
        assert npv < 0

    def test_zero_discount_rate(self) -> None:
        # NPV = (10k - 2k) * 20 - 50k = 160k - 50k = 110k
        npv = calc_npv(50_000, 10_000, 2_000, 0.0, 20)
        assert npv == pytest.approx(110_000.0)

    def test_zero_revenue_means_negative_npv(self) -> None:
        npv = calc_npv(100_000, 0, 5_000, 0.05, 20)
        assert npv < 0


class TestCalcSimplePayback:
    def test_basic_case(self) -> None:
        # 100k CAPEX, 20k net annual
        pb = calc_simple_payback(100_000, 25_000, 5_000)
        assert pb == pytest.approx(5.0)

    def test_zero_net_annual_returns_inf(self) -> None:
        pb = calc_simple_payback(100_000, 5_000, 5_000)
        assert pb == float("inf")

    def test_negative_net_returns_inf(self) -> None:
        pb = calc_simple_payback(100_000, 1_000, 5_000)
        assert pb == float("inf")

    def test_immediate_payback(self) -> None:
        pb = calc_simple_payback(10_000, 20_000, 0)
        assert pb == pytest.approx(0.5)
