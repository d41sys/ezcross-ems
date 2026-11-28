"""Tests for OptimizationAlgorithm ABC and RuleBasedDispatch."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.building import Building
from ezcross_engine.data import EnergyProfile, ForecastBundle
from ezcross_engine.devices import Battery
from ezcross_engine.district import District
from ezcross_engine.results import Solution
from ezcross_engine.scenario import Scenario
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


def _scenario(n: int = 24) -> Scenario:
    building = Building(energy_profile=EnergyProfile(values=tuple([5.0] * n)))
    district = District(buildings=(building,), horizon_hours=n)
    forecast = ForecastBundle(
        demand=_series("electric_demand", tuple([5.0] * n)),
        pv=_series("pv_generation", tuple([2.0] * n)),
    )
    return Scenario(
        name="algo-test",
        district=district,
        forecasts=forecast,
        horizon_hours=n,
    )


def _battery_scenario() -> Scenario:
    demand = (5.0,) * 6 + (9.0,) * 6 + (4.0,) * 6 + (8.0,) * 6
    pv = (0.0,) * 6 + (1.0,) * 4 + (7.0,) * 8 + (0.0,) * 6
    price = (0.12,) * 6 + (0.34,) * 6 + (0.08,) * 6 + (0.28,) * 6
    building = Building(
        energy_profile=EnergyProfile(values=demand),
        battery=Battery(
            capacity_kwh=18.0,
            max_charge_kw=4.0,
            max_discharge_kw=4.0,
            soc_initial=0.5,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
        ),
    )
    district = District(buildings=(building,), horizon_hours=24, grid_limit_kw=10.0)
    forecast = ForecastBundle(
        demand=_series("electric_demand", demand),
        pv=_series("pv_generation", pv),
        price=_series("price", price, unit="EUR/kWh"),
        pricing_export=_series("export_price", (0.05,) * 24, unit="EUR/kWh"),
    )
    return Scenario(
        name="ai-algo-test",
        district=district,
        forecasts=forecast,
        horizon_hours=24,
        overrides={"ai_seed": 42.0, "ai_episodes": 8.0},
    )


class TestABCEnforcement:
    def test_cannot_instantiate_base(self) -> None:
        with pytest.raises(TypeError):
            OptimizationAlgorithm()  # type: ignore[abstract]


class TestRuleBasedDispatch:
    def test_name(self) -> None:
        assert RuleBasedDispatch().name == "rule_based"

    def test_energy_balance_holds_every_step(self) -> None:
        solution = RuleBasedDispatch().solve(_battery_scenario())
        seq = solution.sequences
        balance = (
            seq["pv_kw"] - seq["curtailment_kw"] + seq["grid_import_kw"] - seq["grid_export_kw"]
            + seq["battery_discharge_kw"] - seq["battery_charge_kw"] + seq["unserved_kw"]
            - seq["demand_kw"]
        )
        assert float(abs(balance).max()) < 1e-9
        assert solution.is_feasible

    def test_import_limit_below_demand_is_infeasible(self) -> None:
        scenario = _battery_scenario()
        # 1 kW import cannot cover the 8-9 kW evening demand once the battery is empty.
        district = scenario.district.model_copy(update={"grid_limit_kw": 1.0})
        solution = RuleBasedDispatch().solve(scenario.model_copy(update={"district": district}))
        assert solution.status == "infeasible"
        assert not solution.is_feasible
        assert solution.metadata.extra_info["unserved_energy_kwh"] > 0.0
        assert solution.metadata.extra_info["unserved_steps"] > 0

    def test_solve_returns_solution(self) -> None:
        solution = RuleBasedDispatch().solve(_scenario())
        assert isinstance(solution, Solution)
        assert solution.is_feasible

    def test_dispatch_length(self) -> None:
        solution = RuleBasedDispatch().solve(_scenario(48))
        assert solution.horizon_hours == 48

    def test_solution_is_immutable(self) -> None:
        solution = RuleBasedDispatch().solve(_scenario())
        with pytest.raises(ValidationError):
            solution.status = "other"  # type: ignore[misc]

    def test_metadata(self) -> None:
        meta = RuleBasedDispatch().metadata()
        assert meta.name == "rule_based"
        assert meta.requires_extras == ()

    def test_compare_template_method(self) -> None:
        algo = RuleBasedDispatch()
        result = algo.compare(algo, _scenario())
        assert "delta_cost_eur" in result

    def test_backtest_template_method(self) -> None:
        algo = RuleBasedDispatch()
        scenario = _scenario()
        forecasts = [scenario.forecasts for _ in range(3)]
        solutions = algo.backtest(scenario, forecasts)
        assert len(solutions) == 3

    def test_self_sufficiency_capped_when_battery_absorbs_pv_surplus(self) -> None:
        """PV surplus absorbed by the battery (not exported or curtailed) must not
        push self_sufficiency_pct past 100% — physically self-sufficiency cannot
        exceed the demand it serves, and KPIs.self_sufficiency_pct is bounded
        [0, 100] by schema. Previously this raised a pydantic ValidationError."""
        n = 24
        demand = tuple([1.0] * n)  # tiny demand
        pv = tuple([10.0] * n)  # large PV surplus every hour
        building = Building(
            energy_profile=EnergyProfile(values=demand),
            battery=Battery(
                capacity_kwh=500.0,  # large enough to absorb all surplus, never exports
                max_charge_kw=20.0,
                max_discharge_kw=20.0,
                soc_initial=0.1,
                soc_min=0.0,
                soc_max=1.0,
                charge_efficiency=1.0,
                discharge_efficiency=1.0,
            ),
        )
        district = District(
            buildings=(building,), horizon_hours=n, grid_limit_kw=0.01
        )
        forecast = ForecastBundle(
            demand=_series("electric_demand", demand),
            pv=_series("pv_generation", pv),
        )
        scenario = Scenario(
            name="pv-surplus-test",
            district=district,
            forecasts=forecast,
            horizon_hours=n,
        )

        solution = RuleBasedDispatch().solve(scenario)

        assert 0.0 <= solution.kpis.self_sufficiency_pct <= 100.0


class TestSimpleAIDispatch:
    def test_respects_physical_limits(self) -> None:
        from ezcross_engine.algorithms.ai_dispatch import SimpleAIDispatch

        scenario = _battery_scenario()
        battery = scenario.district.buildings[0].battery
        assert battery is not None

        solution = SimpleAIDispatch().solve(scenario)
        dispatch = solution.dispatch

        assert (
            max(hour.grid_import_kw for hour in dispatch)
            <= scenario.district.grid_limit_kw
        )
        assert (
            max(hour.grid_export_kw for hour in dispatch)
            <= scenario.district.grid_limit_kw
        )
        assert max(
            hour.battery_charge_kw for hour in dispatch
        ) <= battery.max_charge_kw
        assert max(
            hour.battery_discharge_kw for hour in dispatch
        ) <= battery.max_discharge_kw
        assert min(hour.battery_soc for hour in dispatch) >= (
            battery.capacity_kwh * battery.soc_min
        )
        assert max(hour.battery_soc for hour in dispatch) <= (
            battery.capacity_kwh * battery.soc_max
        )

    def test_no_battery_returns_no_storage_dispatch(self) -> None:
        from ezcross_engine.algorithms.ai_dispatch import SimpleAIDispatch

        solution = SimpleAIDispatch().solve(_scenario())

        assert solution.is_feasible
        assert all(hour.battery_charge_kw == 0.0 for hour in solution.dispatch)
        assert all(hour.battery_discharge_kw == 0.0 for hour in solution.dispatch)

    def test_cost_and_peak_are_no_worse_than_no_storage_baseline(self) -> None:
        from ezcross_engine.algorithms.ai_dispatch import SimpleAIDispatch

        scenario = _battery_scenario()
        baseline_building = scenario.district.buildings[0].model_copy(
            update={"battery": None}
        )
        baseline = scenario.model_copy(
            update={
                "district": scenario.district.model_copy(
                    update={"buildings": (baseline_building,)}
                )
            }
        )

        baseline_solution = SimpleAIDispatch().solve(baseline)
        ai_solution = SimpleAIDispatch().solve(scenario)

        assert ai_solution.kpis.total_cost_eur <= baseline_solution.kpis.total_cost_eur
        assert ai_solution.kpis.peak_import_kw <= baseline_solution.kpis.peak_import_kw
