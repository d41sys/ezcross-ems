"""Unit tests for app.services.calculations.kpi_suite — Phase D.

Pure-function tests: no DB, no HTTP, no fixtures.
Target: at least 15 test cases covering all KPI groups.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services.calculations.kpi_suite import (
    _emission_factor,
    compute_full_kpi_suite,
)

# ---------------------------------------------------------------------------
# Shared test data builders
# ---------------------------------------------------------------------------

_TARIFF_IMPORT_24H: list[float] = [
    0.22,
    0.21,
    0.20,
    0.20,
    0.19,
    0.20,
    0.23,
    0.26,
    0.28,
    0.27,
    0.25,
    0.24,
    0.23,
    0.23,
    0.24,
    0.25,
    0.27,
    0.29,
    0.30,
    0.28,
    0.26,
    0.25,
    0.24,
    0.22,
]
_TARIFF_EXPORT_24H: list[float] = [v * 0.7 for v in _TARIFF_IMPORT_24H]


def _make_dispatch(
    n: int = 24,
    grid_import_kw: float = 5.0,
    grid_export_kw: float = 0.0,
    pv_kw: float = 3.0,
    bat_charge_kw: float = 0.0,
    bat_discharge_kw: float = 0.0,
    bat_soc: float = 0.0,
) -> list[dict[str, Any]]:
    """Build a uniform hourly dispatch list."""
    return [
        {
            "hour": h,
            "pv_kw": pv_kw,
            "battery_charge_kw": bat_charge_kw,
            "battery_discharge_kw": bat_discharge_kw,
            "grid_import_kw": grid_import_kw,
            "grid_export_kw": grid_export_kw,
            "battery_soc": bat_soc,
        }
        for h in range(n)
    ]


def _make_forecast(n: int, value: float) -> list[float]:
    return [value] * n


def _default_kwargs(**overrides: Any) -> dict[str, Any]:
    """Return a complete set of kwargs with sensible defaults."""
    base: dict[str, Any] = {
        "dispatch": _make_dispatch(),
        "pv_forecast_p50": _make_forecast(24, 3.0),
        "demand_forecast": _make_forecast(24, 8.0),
        "tariffs_import": _TARIFF_IMPORT_24H,
        "tariffs_export": _TARIFF_EXPORT_24H,
        "capex_eur": 20_000.0,
        "discount_rate": 0.05,
        "project_lifetime_years": 20,
        "country": "NL",
        "algorithm": "rule_based",
        "solve_time_s": 0.012,
        "forecast_mape_pct": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# D.1  Energy KPIs
# ---------------------------------------------------------------------------


class TestEnergyKpis:
    def test_zero_pv_zero_self_sufficiency(self) -> None:
        """All demand from grid -> self_sufficiency close to 0."""
        dispatch = _make_dispatch(grid_import_kw=10.0, pv_kw=0.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=_make_forecast(24, 0.0),
                demand_forecast=_make_forecast(24, 10.0),
            )
        )
        assert kpis["self_sufficiency_pct"] == pytest.approx(0.0, abs=0.01)

    def test_zero_pv_self_consumption_is_zero(self) -> None:
        """No PV generation -> self_consumption_pct = 0."""
        dispatch = _make_dispatch(pv_kw=0.0, grid_export_kw=0.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=_make_forecast(24, 0.0),
            )
        )
        assert kpis["self_consumption_pct"] == pytest.approx(0.0, abs=0.01)

    def test_full_pv_coverage_high_self_sufficiency(self) -> None:
        """PV covers all demand -> self_sufficiency approaches 100%."""
        dispatch = _make_dispatch(
            grid_import_kw=0.0,
            grid_export_kw=0.0,
            pv_kw=10.0,
        )
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=_make_forecast(24, 10.0),
                demand_forecast=_make_forecast(24, 10.0),
            )
        )
        assert kpis["self_sufficiency_pct"] == pytest.approx(100.0, abs=0.01)

    def test_full_pv_no_export_100_self_consumption(self) -> None:
        """PV fully consumed on site (no export) -> self_consumption = 100%."""
        dispatch = _make_dispatch(
            pv_kw=5.0,
            grid_import_kw=2.0,
            grid_export_kw=0.0,
        )
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=_make_forecast(24, 5.0),
                demand_forecast=_make_forecast(24, 7.0),
            )
        )
        assert kpis["self_consumption_pct"] == pytest.approx(100.0, abs=0.01)

    def test_grid_import_export_totals(self) -> None:
        """grid_import_kwh and grid_export_kwh are correct sums."""
        dispatch = _make_dispatch(n=24, grid_import_kw=3.0, grid_export_kw=1.0)
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["grid_import_kwh"] == pytest.approx(3.0 * 24, rel=0.01)
        assert kpis["grid_export_kwh"] == pytest.approx(1.0 * 24, rel=0.01)

    def test_peak_import_kw(self) -> None:
        """peak_import_kw is the maximum hourly grid import."""
        dispatch = _make_dispatch(n=24, grid_import_kw=5.0)
        # Override one hour with a spike
        dispatch[12] = {**dispatch[12], "grid_import_kw": 15.0}
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["peak_import_kw"] == pytest.approx(15.0, abs=0.01)

    def test_battery_cycles_without_battery(self) -> None:
        """No battery activity -> battery_cycles is None."""
        dispatch = _make_dispatch(bat_charge_kw=0.0, bat_discharge_kw=0.0, bat_soc=0.0)
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["battery_cycles"] is None

    def test_battery_cycles_with_battery(self) -> None:
        """Active battery -> battery_cycles is a non-negative float."""
        dispatch = _make_dispatch(
            bat_charge_kw=5.0,
            bat_discharge_kw=3.0,
            bat_soc=20.0,
        )
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["battery_cycles"] is not None
        assert kpis["battery_cycles"] >= 0.0


# ---------------------------------------------------------------------------
# D.2  Economic KPIs
# ---------------------------------------------------------------------------


class TestEconomicKpis:
    def test_total_cost_eur_positive_import(self) -> None:
        """Pure grid import produces positive total_cost_eur."""
        dispatch = _make_dispatch(grid_import_kw=10.0, grid_export_kw=0.0)
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["total_cost_eur"] > 0.0

    def test_total_cost_eur_with_export_reduces_cost(self) -> None:
        """Export revenue reduces total_cost vs. no export."""
        base = _make_dispatch(grid_import_kw=5.0, grid_export_kw=0.0)
        with_export = _make_dispatch(grid_import_kw=5.0, grid_export_kw=2.0)
        kpis_base = compute_full_kpi_suite(**_default_kwargs(dispatch=base))
        kpis_export = compute_full_kpi_suite(**_default_kwargs(dispatch=with_export))
        assert kpis_export["total_cost_eur"] < kpis_base["total_cost_eur"]

    def test_npv_calculation_zero_capex(self) -> None:
        """Zero capex with positive savings -> NPV > 0."""
        dispatch = _make_dispatch(grid_import_kw=1.0, grid_export_kw=2.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                demand_forecast=_make_forecast(24, 10.0),
                capex_eur=0.0,
            )
        )
        # With savings and zero capex, NPV must be positive
        assert kpis["npv_eur"] > 0.0

    def test_npv_high_capex_negative(self) -> None:
        """Very high capex with minimal savings -> NPV < 0."""
        dispatch = _make_dispatch(grid_import_kw=9.9, grid_export_kw=0.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                demand_forecast=_make_forecast(24, 10.0),
                capex_eur=1_000_000.0,
            )
        )
        assert kpis["npv_eur"] < 0.0

    def test_lcoe_is_float(self) -> None:
        """lcoe_eur_kwh is always a float (not None)."""
        kpis = compute_full_kpi_suite(**_default_kwargs())
        assert isinstance(kpis["lcoe_eur_kwh"], float)

    def test_grid_savings_pct_zero_when_no_pv_no_export(self) -> None:
        """When total_cost ~= baseline, savings pct is near 0."""
        dispatch = _make_dispatch(grid_import_kw=8.0, grid_export_kw=0.0, pv_kw=0.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                pv_forecast_p50=_make_forecast(24, 0.0),
                demand_forecast=_make_forecast(24, 8.0),
            )
        )
        # cost ~= baseline since we import ~same as demand
        assert kpis["grid_savings_eur_pct"] == pytest.approx(0.0, abs=1.0)


# ---------------------------------------------------------------------------
# D.3  Environmental KPIs
# ---------------------------------------------------------------------------


class TestEnvironmentalKpis:
    def test_co2_nl_factor(self) -> None:
        """CO2 emissions use NL factor 0.389 kgCO2/kWh."""
        grid_import_kw = 10.0
        n = 24
        dispatch = _make_dispatch(n=n, grid_import_kw=grid_import_kw)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                country="NL",
            )
        )
        expected_kg = round(grid_import_kw * n * 0.389, 2)
        assert kpis["co2_emissions_kg"] == pytest.approx(expected_kg, rel=0.01)

    def test_co2_se_lower_than_nl(self) -> None:
        """Sweden (0.013) produces much less CO2 than Netherlands (0.389)."""
        dispatch = _make_dispatch(grid_import_kw=10.0)
        kpis_nl = compute_full_kpi_suite(
            **_default_kwargs(dispatch=dispatch, country="NL")
        )
        kpis_se = compute_full_kpi_suite(
            **_default_kwargs(dispatch=dispatch, country="SE")
        )
        assert kpis_se["co2_emissions_kg"] < kpis_nl["co2_emissions_kg"]

    def test_co2_unknown_country_uses_eu_factor(self) -> None:
        """Unknown country code falls back to EU average 0.295."""
        assert _emission_factor("XX") == pytest.approx(0.295, rel=0.001)

    def test_renewable_share_zero_import_is_100(self) -> None:
        """Zero grid import -> renewable_share_pct = 100%."""
        dispatch = _make_dispatch(grid_import_kw=0.0, pv_kw=8.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                demand_forecast=_make_forecast(24, 8.0),
            )
        )
        assert kpis["renewable_share_pct"] == pytest.approx(100.0, abs=0.01)

    def test_co2_savings_positive_vs_zero_grid(self) -> None:
        """When import < demand, CO2 savings should be positive."""
        dispatch = _make_dispatch(grid_import_kw=3.0, pv_kw=5.0)
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=dispatch,
                demand_forecast=_make_forecast(24, 8.0),
                country="NL",
            )
        )
        assert kpis["co2_savings_kg"] > 0.0


# ---------------------------------------------------------------------------
# D.4  Operational KPIs
# ---------------------------------------------------------------------------


class TestOperationalKpis:
    def test_algorithm_passthrough(self) -> None:
        """algorithm key matches the one passed in."""
        kpis = compute_full_kpi_suite(**_default_kwargs(algorithm="milp"))
        assert kpis["algorithm"] == "milp"

    def test_solve_time_rounded(self) -> None:
        """solve_time_s is stored rounded to 2 decimals."""
        kpis = compute_full_kpi_suite(**_default_kwargs(solve_time_s=0.12345))
        assert kpis["solve_time_s"] == pytest.approx(0.12, abs=0.005)

    def test_forecast_mape_none(self) -> None:
        """forecast_mape_pct=None passes through as None."""
        kpis = compute_full_kpi_suite(**_default_kwargs(forecast_mape_pct=None))
        assert kpis["forecast_mape_pct"] is None

    def test_forecast_mape_provided(self) -> None:
        """forecast_mape_pct is rounded and stored."""
        kpis = compute_full_kpi_suite(**_default_kwargs(forecast_mape_pct=7.654))
        assert kpis["forecast_mape_pct"] == pytest.approx(7.65, abs=0.005)

    def test_end_of_day_soc_with_battery(self) -> None:
        """Active battery -> end_of_day_soc_pct is non-None."""
        dispatch = _make_dispatch(bat_charge_kw=5.0, bat_soc=20.0)
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["end_of_day_soc_pct"] is not None

    def test_end_of_day_soc_without_battery_is_none(self) -> None:
        """No battery activity -> end_of_day_soc_pct is None."""
        dispatch = _make_dispatch(bat_charge_kw=0.0, bat_soc=0.0)
        kpis = compute_full_kpi_suite(**_default_kwargs(dispatch=dispatch))
        assert kpis["end_of_day_soc_pct"] is None


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_empty_dispatch_returns_defaults(self) -> None:
        """Empty dispatch list -> all energy/economic KPIs are zero or None."""
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                dispatch=[],
                pv_forecast_p50=[],
                demand_forecast=[],
                tariffs_import=[],
                tariffs_export=[],
            )
        )
        assert kpis["self_sufficiency_pct"] == 0.0
        assert kpis["grid_import_kwh"] == 0.0
        assert kpis["battery_cycles"] is None
        assert kpis["end_of_day_soc_pct"] is None

    def test_all_keys_present(self) -> None:
        """The output dict contains all expected KPI keys."""
        required_keys = {
            "self_sufficiency_pct",
            "self_consumption_pct",
            "grid_import_kwh",
            "grid_export_kwh",
            "peak_import_kw",
            "battery_cycles",
            "total_cost_eur",
            "grid_savings_eur_pct",
            "simple_payback_years",
            "npv_eur",
            "lcoe_eur_kwh",
            "co2_emissions_kg",
            "co2_savings_kg",
            "renewable_share_pct",
            "algorithm",
            "solve_time_s",
            "forecast_mape_pct",
            "end_of_day_soc_pct",
        }
        kpis = compute_full_kpi_suite(**_default_kwargs())
        assert required_keys.issubset(kpis.keys())

    def test_short_tariff_list_does_not_crash(self) -> None:
        """Tariff list shorter than dispatch does not raise an error."""
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                tariffs_import=[0.25],  # only 1 element for 24-h dispatch
                tariffs_export=[0.15],
            )
        )
        assert isinstance(kpis["total_cost_eur"], float)

    def test_capex_zero_simple_payback_is_zero_or_none(self) -> None:
        """Zero capex -> simple_payback_years should be 0 or very small."""
        kpis = compute_full_kpi_suite(**_default_kwargs(capex_eur=0.0))
        if kpis["simple_payback_years"] is not None:
            assert kpis["simple_payback_years"] == pytest.approx(0.0, abs=0.01)

    def test_zero_demand_no_division_error(self) -> None:
        """Zero demand forecast does not raise ZeroDivisionError."""
        kpis = compute_full_kpi_suite(
            **_default_kwargs(
                demand_forecast=_make_forecast(24, 0.0),
            )
        )
        assert kpis["self_sufficiency_pct"] == 0.0
        assert kpis["renewable_share_pct"] == 0.0
