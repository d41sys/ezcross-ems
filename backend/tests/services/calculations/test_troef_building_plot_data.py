"""Unit and edge-case tests for app.services.calculations.troef_building_plot_data."""

from __future__ import annotations

import numpy as np
import pytest

from app.services.calculations.troef_building_plot_data import (
    _hourly_timestamps,
    build_chart_series,
    to_chart_series,
)
from app.services.calculations.troef_building_solver import (
    DailyDispatchResult,
    SolverParams,
    TroefSolverInput,
    TroefSolverResult,
    solve_building_day,
    solve_day,
)


def _sample_solver_params(
    *,
    pv_factor: float = 1.0,
    bat_factor: float = 1.0,
) -> SolverParams:
    return SolverParams(
        pv_factor=pv_factor,
        bat_factor=bat_factor,
        bat_cycle=2,
        soc_max=0.9,
        soc_min=0.1,
        soc_last=0.5,
        sim_power_use=0.8,
        sim_power_contract=50.0,
        bat_cap=20.0,
        bat_lim_rate=10.0,
        bat_ch_eff=0.95,
        bat_disch_eff=0.95,
    )


class TestHourlyTimestamps:
    def test_default_year_length_and_endpoints(self) -> None:
        ts = _hourly_timestamps()
        assert len(ts) == 8760
        assert ts[0] == "2025-01-01T00:00:00"
        assert ts[-1] == "2025-12-31T23:00:00"

    def test_custom_short_and_leap_year_horizons(self) -> None:
        short = _hourly_timestamps(year=2025, n_hours=24)
        assert len(short) == 24
        assert short[0] == "2025-01-01T00:00:00"
        assert short[-1] == "2025-01-01T23:00:00"

        leap = _hourly_timestamps(year=2024, n_hours=8784)
        assert len(leap) == 8784
        assert leap[0] == "2024-01-01T00:00:00"
        assert leap[-1] == "2024-12-31T23:00:00"

    def test_zero_or_negative_hours_returns_empty(self) -> None:
        assert _hourly_timestamps(2025, 0) == []
        assert _hourly_timestamps(2025, -5) == []


class TestBuildChartSeries:
    def test_output_schema_and_values_for_single_day(self) -> None:
        demand = np.full(24, 5.0)
        pv = np.array([0.0] * 8 + [12.0] * 8 + [0.0] * 8)
        day_result = solve_day(demand, pv, _sample_solver_params())

        chart = build_chart_series(demand, pv, [day_result], year=2025)

        assert set(chart.keys()) == {"combined", "exchange", "battery", "soc"}

        combined = chart["combined"]
        exchange = chart["exchange"]
        battery = chart["battery"]
        soc = chart["soc"]
        assert isinstance(combined, dict)
        assert isinstance(exchange, dict)
        assert isinstance(battery, dict)
        assert isinstance(soc, dict)

        assert set(combined.keys()) == {"demand", "pv", "net_load"}
        assert set(exchange.keys()) == {"P_imp", "P_exp"}
        assert set(battery.keys()) == {"B_ch_est", "B_dis_est"}
        assert set(soc.keys()) == {"SOC"}

        for group in (combined, exchange, battery, soc):
            for series in group.values():
                assert len(series) == 24
                assert series[0]["x"] == "2025-01-01T00:00:00"
                assert series[-1]["x"] == "2025-01-01T23:00:00"
                assert all(isinstance(pt["y"], float) for pt in series)

        # Verify net_load == demand - pv at every timestep
        for h in range(24):
            assert combined["net_load"][h]["y"] == pytest.approx(
                round(float(demand[h] - pv[h]), 4)
            )

    def test_empty_results_and_empty_arrays_do_not_crash(self) -> None:
        chart = build_chart_series(
            np.array([], dtype=float),
            np.array([], dtype=float),
            [],
            year=2025,
        )
        assert set(chart.keys()) == {"combined", "exchange", "battery", "soc"}
        for group in chart.values():
            assert isinstance(group, dict)
            for series in group.values():
                assert series == []

    def test_mismatched_demand_and_pv_lengths_handled_safely(self) -> None:
        demand = np.array([10.0, 20.0, 30.0, 40.0])
        pv = np.array([4.0, 5.0])
        chart = build_chart_series(demand, pv, [], year=2025)

        combined = chart["combined"]
        assert isinstance(combined, dict)
        assert len(combined["demand"]) == 4
        assert len(combined["pv"]) == 2
        assert len(combined["net_load"]) == 2
        assert combined["net_load"][0]["y"] == pytest.approx(6.0)
        assert combined["net_load"][1]["y"] == pytest.approx(15.0)

    def test_zero_pv_and_zero_battery_edge_case(self) -> None:
        demand = np.full(24, 8.0)
        pv = np.zeros(24)
        day_result = solve_day(
            demand,
            pv,
            _sample_solver_params(pv_factor=0.0, bat_factor=0.0),
        )
        chart = build_chart_series(demand, pv, [day_result], year=2025)

        combined = chart["combined"]
        exchange = chart["exchange"]
        battery = chart["battery"]
        soc = chart["soc"]
        assert isinstance(combined, dict)
        assert isinstance(exchange, dict)
        assert isinstance(battery, dict)
        assert isinstance(soc, dict)

        assert all(pt["y"] == 0.0 for pt in combined["pv"])
        assert all(pt["y"] == 8.0 for pt in combined["net_load"])
        assert all(pt["y"] == 8.0 for pt in exchange["P_imp"])
        assert all(pt["y"] == 0.0 for pt in exchange["P_exp"])
        assert all(pt["y"] == 0.0 for pt in battery["B_ch_est"])
        assert all(pt["y"] == 0.0 for pt in battery["B_dis_est"])
        # solve_day retains fractional initial SoC (0.5) when bat_factor == 0
        assert [pt["y"] for pt in soc["SOC"]] == [
            round(float(v), 4) for v in day_result.SOC
        ]

    def test_leap_year_366_days_not_truncated(self) -> None:
        n_days = 366
        n_hours = n_days * 24
        demand = np.ones(n_hours)
        pv = np.zeros(n_hours)
        dummy_day = DailyDispatchResult(
            B_ch_est=np.zeros(24),
            B_dis_est=np.zeros(24),
            SOC=np.zeros(24),
            P_imp=np.ones(24),
            P_exp=np.zeros(24),
        )
        chart = build_chart_series(demand, pv, [dummy_day] * n_days, year=2024)

        exchange = chart["exchange"]
        assert isinstance(exchange, dict)
        assert len(exchange["P_imp"]) == 8784
        assert exchange["P_imp"][-1]["x"] == "2024-12-31T23:00:00"


class TestToChartSeries:
    def test_output_schema_and_values_for_day_dispatch(self) -> None:
        demand = [4.0] * 24
        pv = [0.0] * 8 + [10.0] * 8 + [0.0] * 8
        inp = TroefSolverInput(
            demand=demand,
            pv=pv,
            prices_import=[0.25] * 24,
            prices_export=[0.08] * 24,
            bat_cap=15.0,
            bat_lim_rate=5.0,
            bat_ch_eff=0.95,
            bat_disch_eff=0.95,
            soc_max=0.9,
            soc_min=0.1,
            soc_last=0.5,
            bat_cycle=365,
            sim_power_contract=50.0,
        )
        result = solve_building_day(inp, day_index=0)
        series = to_chart_series(result, demand, pv)

        expected_keys = {
            "demand",
            "pv",
            "grid_import",
            "grid_export",
            "battery_charge",
            "battery_discharge",
            "soc",
            "net_load",
        }
        assert set(series.keys()) == expected_keys
        for values in series.values():
            assert len(values) == 24
        assert series["net_load"] == [d - p for d, p in zip(demand, pv, strict=True)]

    def test_empty_series(self) -> None:
        empty_res = TroefSolverResult(
            p_import=[],
            p_export=[],
            b_charge=[],
            b_discharge=[],
            soc=[],
        )
        series = to_chart_series(empty_res, [], [])
        assert all(v == [] for v in series.values())

    def test_zero_pv_zero_battery(self) -> None:
        demand = [6.0] * 24
        pv = [0.0] * 24
        inp = TroefSolverInput(
            demand=demand,
            pv=pv,
            prices_import=[0.25] * 24,
            prices_export=[0.08] * 24,
            bat_cap=0.0,
            bat_lim_rate=0.0,
            bat_ch_eff=0.95,
            bat_disch_eff=0.95,
            soc_max=0.9,
            soc_min=0.1,
            soc_last=0.5,
            bat_cycle=0,
            sim_power_contract=50.0,
        )
        result = solve_building_day(inp, day_index=0)
        series = to_chart_series(result, demand, pv)

        assert series["grid_import"] == [6.0] * 24
        assert series["grid_export"] == [0.0] * 24
        assert series["battery_charge"] == [0.0] * 24
        assert series["battery_discharge"] == [0.0] * 24
        assert series["soc"] == [0.0] * 24
        assert series["net_load"] == [6.0] * 24

    def test_mismatched_lengths_and_copy_isolation(self) -> None:
        demand = [10.0, 20.0, 30.0]
        pv = [2.0, 5.0]
        res = TroefSolverResult(
            p_import=[8.0, 15.0],
            p_export=[0.0, 0.0],
            b_charge=[0.0, 0.0],
            b_discharge=[0.0, 0.0],
            soc=[0.0, 0.0],
        )
        series = to_chart_series(res, demand, pv)
        assert series["net_load"] == [8.0, 15.0]

        # Mutating returned series must not mutate caller inputs
        series["demand"].append(999.0)
        series["grid_import"].append(999.0)
        assert len(demand) == 3
        assert len(res.p_import) == 2
