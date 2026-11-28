"""Tests for the run_optimization() entrypoint."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Scenario,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.results import Solution
from ezcross_engine.timeseries import TimeSeries


def _series(kind: str, values: tuple[float, ...], *, unit: str = "kW") -> TimeSeries:
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _scenario() -> Scenario:
    building = Building(energy_profile=EnergyProfile(values=tuple([4.0] * 24)))
    district = District(buildings=(building,), horizon_hours=24)
    forecast = ForecastBundle(
        demand=_series("electric_demand", tuple([4.0] * 24)),
        pv=_series("pv_generation", tuple([1.5] * 24)),
        price=_series("price", tuple([0.1] * 24), unit="EUR/kWh"),
    )
    return Scenario(
        name="test",
        district=district,
        forecasts=forecast,
        horizon_hours=24,
    )


def _battery_scenario(*, seed: int = 42) -> Scenario:
    demand = (5.0,) * 6 + (9.0,) * 6 + (4.0,) * 6 + (8.0,) * 6
    pv = (0.0,) * 6 + (2.0,) * 4 + (7.0,) * 8 + (0.0,) * 6
    prices = (0.12,) * 6 + (0.34,) * 6 + (0.08,) * 6 + (0.28,) * 6
    building = Building(
        energy_profile=EnergyProfile(values=demand),
        battery=Battery(
            capacity_kwh=20.0,
            max_charge_kw=5.0,
            max_discharge_kw=5.0,
            soc_initial=0.5,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
        ),
    )
    district = District(buildings=(building,), horizon_hours=24, grid_limit_kw=12.0)
    forecast = ForecastBundle(
        demand=_series("electric_demand", demand),
        pv=_series("pv_generation", pv),
        price=_series("price", prices, unit="EUR/kWh"),
        pricing_export=_series("export_price", (0.05,) * 24, unit="EUR/kWh"),
    )
    return Scenario(
        name="battery-ai-test",
        district=district,
        forecasts=forecast,
        horizon_hours=24,
        overrides={"ai_seed": float(seed), "ai_episodes": 8.0},
    )


class TestRunOptimization:
    def test_default_algorithm(self) -> None:
        sol = run_optimization(_scenario())
        assert isinstance(sol, Solution)
        assert sol.algorithm == "rule_based"

    def test_explicit_rule_based_slug(self) -> None:
        sol = run_optimization(_scenario(), algorithm="rule_based")
        assert sol.is_feasible

    def test_algorithm_instance(self) -> None:
        from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

        sol = run_optimization(_scenario(), algorithm=RuleBasedDispatch())
        assert sol.algorithm == "rule_based"

    def test_unknown_slug_raises(self) -> None:
        with pytest.raises(ValueError, match="Unknown algorithm"):
            run_optimization(_scenario(), algorithm="nonexistent")

    def test_bad_type_raises(self) -> None:
        with pytest.raises(TypeError):
            run_optimization(_scenario(), algorithm=42)  # type: ignore[arg-type]

    def test_legacy_call_style(self) -> None:
        scenario = _scenario()
        sol = run_optimization(
            scenario.district,
            scenario.forecasts,
            algorithm="rule_based",
        )
        assert sol.algorithm == "rule_based"

    def test_kpi_fields_present(self) -> None:
        sol = run_optimization(_scenario())
        assert sol.kpis.grid_import_kwh >= 0
        assert 0.0 <= sol.kpis.self_consumption_pct <= 100.0
        assert 0.0 <= sol.kpis.self_sufficiency_pct <= 100.0

    def test_ai_dispatch_slug_returns_feasible_solution(self) -> None:
        sol = run_optimization(_battery_scenario(), algorithm="ai_dispatch")

        assert sol.algorithm == "ai_dispatch"
        assert sol.is_feasible
        assert sol.horizon_hours == 24

    def test_ai_dispatch_is_deterministic_for_same_seed(self) -> None:
        first = run_optimization(_battery_scenario(seed=7), algorithm="ai_dispatch")
        second = run_optimization(_battery_scenario(seed=7), algorithm="ai_dispatch")

        assert first.scalars == second.scalars
        assert first.dispatch == second.dispatch
