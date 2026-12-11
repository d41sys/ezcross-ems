"""Unit tests for receding-horizon MPCDispatch in ezcross-engine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Scenario,
    run_optimization,
)
from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.algorithms.mpc import MPCDispatch
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.results import OptimisationStatus, Solution
from ezcross_engine.timeseries import TimeSeries

TOL = 1e-6

REFERENCE_DEMAND = (5.0,) * 6 + (9.0,) * 6 + (4.0,) * 6 + (8.0,) * 6
REFERENCE_PV = (0.0,) * 6 + (1.0,) * 4 + (7.0,) * 8 + (0.0,) * 6
REFERENCE_IMPORT = (0.12,) * 6 + (0.34,) * 6 + (0.08,) * 6 + (0.28,) * 6
REFERENCE_EXPORT = (0.05,) * 24


def _series(
    kind: str,
    values: tuple[float, ...],
    *,
    unit: str = "kW",
    cadence_minutes: int = 60,
) -> TimeSeries:
    start = datetime(2021, 1, 1, tzinfo=UTC)
    return TimeSeries(
        timestamps=tuple(
            start + timedelta(minutes=cadence_minutes * i) for i in range(len(values))
        ),
        values=values,
        unit=unit,
        cadence_minutes=cadence_minutes,
        kind=kind,
    )


def _make_scenario(
    *,
    demand: tuple[float, ...] = REFERENCE_DEMAND,
    pv: tuple[float, ...] = REFERENCE_PV,
    import_prices: tuple[float, ...] | None = REFERENCE_IMPORT,
    export_prices: tuple[float, ...] | None = REFERENCE_EXPORT,
    battery: Battery | None = None,
    with_default_battery: bool = True,
    grid_limit_kw: float = 10.0,
    cadence_minutes: int = 60,
    overrides: dict[str, float] | None = None,
) -> Scenario:
    if battery is None and with_default_battery:
        battery = Battery(
            capacity_kwh=18.0,
            max_charge_kw=4.0,
            max_discharge_kw=4.0,
            soc_initial=0.5,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
        )
    horizon_steps = len(demand)
    building = Building(
        energy_profile=EnergyProfile(values=demand, cadence_minutes=cadence_minutes),
        pv_generation=EnergyProfile(values=pv, cadence_minutes=cadence_minutes),
        battery=battery,
    )
    district = District(
        buildings=(building,),
        horizon_hours=horizon_steps,
        grid_limit_kw=grid_limit_kw,
    )
    forecasts = ForecastBundle(
        demand=_series("electric_demand", demand, cadence_minutes=cadence_minutes),
        pv=_series("pv_generation", pv, cadence_minutes=cadence_minutes),
        price=(
            _series(
                "price",
                import_prices,
                unit="EUR/kWh",
                cadence_minutes=cadence_minutes,
            )
            if import_prices is not None
            else None
        ),
        pricing_export=(
            _series(
                "export_price",
                export_prices,
                unit="EUR/kWh",
                cadence_minutes=cadence_minutes,
            )
            if export_prices is not None
            else None
        ),
    )
    return Scenario(
        name="mpc-test",
        district=district,
        forecasts=forecasts,
        horizon_hours=horizon_steps,
        runtime_cadence_minutes=cadence_minutes,
        overrides=overrides or {},
    )


def _assert_physics_invariants(
    solution: Solution,
    scenario: Scenario,
    *,
    expect_exact_balance: bool = True,
) -> None:
    sliced = scenario.slice_forecasts()
    dt_hours = sliced.demand.cadence_minutes / 60.0
    demand = sliced.demand.values
    pv = sliced.pv.values
    grid_limit = scenario.district.grid_limit_kw
    battery = scenario.district.buildings[0].battery

    dispatch = solution.dispatch
    assert len(dispatch) == len(demand)

    prev_soc = (
        battery.capacity_kwh * battery.soc_initial if battery is not None else 0.0
    )
    soc_min = battery.capacity_kwh * battery.soc_min if battery is not None else 0.0
    soc_max = battery.capacity_kwh * battery.soc_max if battery is not None else 0.0
    max_charge = battery.max_charge_kw if battery is not None else 0.0
    max_discharge = battery.max_discharge_kw if battery is not None else 0.0
    eta_c = battery.charge_efficiency if battery is not None else 1.0
    eta_d = battery.discharge_efficiency if battery is not None else 1.0

    unserved_seq = solution.sequences["unserved_kw"].values
    curtail_seq = solution.sequences["curtailment_kw"].values

    for idx, step in enumerate(dispatch):
        assert step.grid_import_kw >= -TOL
        assert step.grid_export_kw >= -TOL
        assert step.grid_import_kw <= grid_limit + TOL
        assert step.grid_export_kw <= grid_limit + TOL
        assert step.battery_charge_kw >= -TOL
        assert step.battery_discharge_kw >= -TOL
        assert step.battery_charge_kw <= max_charge + TOL
        assert step.battery_discharge_kw <= max_discharge + TOL
        assert soc_min - TOL <= step.battery_soc <= soc_max + TOL

        # Non-simultaneous charge/discharge and grid import/export.
        assert min(step.battery_charge_kw, step.battery_discharge_kw) < TOL
        assert min(step.grid_import_kw, step.grid_export_kw) < TOL

        # Exact SoC recurrence.
        expected_soc = (
            prev_soc
            + step.battery_charge_kw * dt_hours * eta_c
            - step.battery_discharge_kw * dt_hours / eta_d
        )
        assert abs(step.battery_soc - expected_soc) < TOL
        prev_soc = step.battery_soc

        # Energy balance (exact when feasible, or including reported slacks).
        lhs = demand[idx] + step.battery_charge_kw - step.battery_discharge_kw - pv[idx]
        rhs = step.grid_import_kw - step.grid_export_kw
        if expect_exact_balance:
            assert abs(lhs - rhs) < TOL
        else:
            assert (
                abs(lhs - (rhs + float(unserved_seq[idx]) - float(curtail_seq[idx])))
                < TOL
            )


class TestMPCInterface:
    def test_inherits_optimization_algorithm_and_metadata(self) -> None:
        algo = MPCDispatch(prediction_horizon=8, control_step=2)
        assert isinstance(algo, OptimizationAlgorithm)
        assert algo.name == "mpc"
        assert algo.prediction_horizon == 8
        assert algo.control_step == 2
        meta = algo.metadata()
        assert meta.name == "mpc"
        assert meta.extra_info["prediction_horizon"] == 8
        assert meta.extra_info["control_step"] == 2

    def test_prediction_window_alias_and_conflict_validation(self) -> None:
        algo = MPCDispatch(prediction_window=6, control_step=1)
        assert algo.prediction_horizon == 6

        with pytest.raises(ValueError, match="Conflicting"):
            MPCDispatch(prediction_horizon=6, prediction_window=12)
        with pytest.raises(ValueError, match="prediction_horizon"):
            MPCDispatch(prediction_horizon=0)
        with pytest.raises(ValueError, match="prediction_horizon"):
            MPCDispatch(prediction_horizon=True)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="control_step"):
            MPCDispatch(control_step=0)
        with pytest.raises(ValueError, match="control_step"):
            MPCDispatch(control_step=True)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="control_step"):
            MPCDispatch(prediction_horizon=2, control_step=4)
        with pytest.raises(ValueError, match="control_step"):
            MPCDispatch(prediction_horizon=1, control_step=2)
        with pytest.raises(ValueError, match="time_limit_s"):
            MPCDispatch(time_limit_s=float("nan"))

    def test_control_step_equal_to_prediction_horizon_is_valid(self) -> None:
        scenario = _make_scenario()
        sol = MPCDispatch(prediction_horizon=6, control_step=6).solve(scenario)
        assert sol.status == OptimisationStatus.OPTIMAL
        assert sol.metadata.extra_info["windows_solved"] == 4
        _assert_physics_invariants(sol, scenario)

    def test_accepts_scenario_and_legacy_district_forecast_and_entrypoint(self) -> None:
        scenario = _make_scenario()
        sol_scenario = MPCDispatch().solve(scenario)
        sol_legacy = MPCDispatch().solve(scenario.district, scenario.forecasts)
        sol_entry = run_optimization(scenario, algorithm="mpc")

        assert sol_scenario.status == OptimisationStatus.OPTIMAL
        assert sol_scenario.dispatch == sol_legacy.dispatch
        assert sol_entry.dispatch == sol_scenario.dispatch
        assert sol_entry.algorithm == "mpc"

    def test_missing_forecast_for_district_raises_type_error(self) -> None:
        scenario = _make_scenario()
        with pytest.raises(TypeError, match="forecast is required"):
            MPCDispatch().solve(scenario.district)


class TestMPCPhysicsAndHorizon:
    def test_reference_site_physics_and_beats_rule_based(self) -> None:
        scenario = _make_scenario()
        sol = MPCDispatch(prediction_horizon=12, control_step=1).solve(scenario)
        rb_sol = RuleBasedDispatch().solve(scenario)

        assert sol.status == OptimisationStatus.OPTIMAL
        assert sol.is_feasible
        _assert_physics_invariants(sol, scenario)
        assert sol.kpis.total_cost_eur < rb_sol.kpis.total_cost_eur
        assert sol.metadata.extra_info["windows_solved"] == 24

    def test_horizon_sensitivity_monotonic_improvement(self) -> None:
        scenario = _make_scenario()
        costs = {
            h: MPCDispatch(prediction_horizon=h, control_step=1)
            .solve(scenario)
            .kpis.total_cost_eur
            for h in (1, 4, 6, 12, 24)
        }
        assert costs[1] > costs[4] > costs[6] > costs[12]
        assert abs(costs[12] - costs[24]) < 1e-5

    def test_control_step_reduces_window_count(self) -> None:
        scenario = _make_scenario()
        sol = MPCDispatch(prediction_horizon=24, control_step=4).solve(scenario)
        assert sol.status == OptimisationStatus.OPTIMAL
        assert sol.metadata.extra_info["windows_solved"] == 6
        _assert_physics_invariants(sol, scenario)

    def test_determinism_across_repeated_runs(self) -> None:
        scenario = _make_scenario()
        sol_a = MPCDispatch(prediction_horizon=8, control_step=1).solve(scenario)
        sol_b = MPCDispatch(prediction_horizon=8, control_step=1).solve(scenario)
        assert sol_a.dispatch == sol_b.dispatch
        assert sol_a.scalars == sol_b.scalars


class TestMPCEdgeCases:
    def test_no_battery_exact_balance(self) -> None:
        scenario = _make_scenario(with_default_battery=False)
        sol = MPCDispatch(prediction_horizon=6).solve(scenario)

        assert sol.status == OptimisationStatus.OPTIMAL
        _assert_physics_invariants(sol, scenario)
        assert all(step.battery_charge_kw == 0.0 for step in sol.dispatch)
        assert all(step.battery_discharge_kw == 0.0 for step in sol.dispatch)
        assert all(step.battery_soc == 0.0 for step in sol.dispatch)

    def test_tight_grid_limit_feasible_via_peak_shaving(self) -> None:
        # Demand peaks at 9 kW while grid limit is 6 kW; battery (4 kW discharge)
        # must preserve/charge energy before the peak to keep import <= 6 kW.
        demand = (4.0,) * 6 + (9.0,) * 4 + (3.0,) * 6 + (8.0,) * 4 + (4.0,) * 4
        pv = (0.0,) * 24
        scenario = _make_scenario(demand=demand, pv=pv, grid_limit_kw=6.0)
        sol = MPCDispatch(prediction_horizon=12, control_step=1).solve(scenario)

        assert sol.status == OptimisationStatus.OPTIMAL
        _assert_physics_invariants(sol, scenario)
        assert max(step.grid_import_kw for step in sol.dispatch) <= 6.0 + TOL

    def test_infeasible_grid_limit_reports_unserved_and_status(self) -> None:
        # Grid limit 1 kW + max discharge 4 kW = 5 kW < 9 kW demand -> infeasible.
        scenario = _make_scenario(grid_limit_kw=1.0)
        sol = MPCDispatch(prediction_horizon=6, control_step=1).solve(scenario)

        assert sol.status == OptimisationStatus.INFEASIBLE
        assert not sol.is_feasible
        assert sol.metadata.extra_info["unserved_energy_kwh"] > 0.0
        assert sol.metadata.extra_info["unserved_steps"] > 0
        _assert_physics_invariants(sol, scenario, expect_exact_balance=False)

    def test_negative_prices_preserve_non_simultaneity_and_charge(self) -> None:
        # Hours 0-5 have negative import prices (-0.10 EUR/kWh) and negative export
        # prices (-0.15 EUR/kWh); hours 6-11 have high positive prices (0.35 EUR/kWh).
        import_prices = (-0.10,) * 6 + (0.35,) * 6 + (0.05,) * 6 + (0.25,) * 6
        export_prices = (-0.15,) * 6 + (0.10,) * 6 + (0.02,) * 6 + (0.05,) * 6
        scenario = _make_scenario(
            import_prices=import_prices,
            export_prices=export_prices,
        )
        sol_a = MPCDispatch(prediction_horizon=12, control_step=1).solve(scenario)
        sol_b = MPCDispatch(prediction_horizon=12, control_step=1).solve(scenario)

        assert sol_a.status == OptimisationStatus.OPTIMAL
        assert sol_a.metadata.extra_info["milp_windows"] > 0
        _assert_physics_invariants(sol_a, scenario)
        # Battery should charge during negative-price morning hours to reach high SoC.
        assert max(step.battery_charge_kw for step in sol_a.dispatch[:6]) > 0.0
        # Determinism on MILP path too.
        assert sol_a.dispatch == sol_b.dispatch

    def test_zero_pv_tariff_arbitrage(self) -> None:
        scenario = _make_scenario(pv=(0.0,) * 24)
        sol = MPCDispatch(prediction_horizon=12, control_step=1).solve(scenario)
        rb_sol = RuleBasedDispatch().solve(scenario)

        assert sol.status == OptimisationStatus.OPTIMAL
        _assert_physics_invariants(sol, scenario)
        assert sol.kpis.pv_generation_kwh == 0.0
        assert sol.kpis.total_cost_eur < rb_sol.kpis.total_cost_eur

    def test_asymmetric_battery_and_lossless_efficiency(self) -> None:
        battery = Battery(
            capacity_kwh=20.0,
            max_charge_kw=2.5,
            max_discharge_kw=5.0,
            soc_initial=0.5,
            soc_min=0.2,
            soc_max=0.8,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
        )
        scenario = _make_scenario(battery=battery)
        sol = MPCDispatch(prediction_horizon=8, control_step=1).solve(scenario)

        assert sol.status == OptimisationStatus.OPTIMAL
        assert sol.metadata.extra_info["milp_windows"] > 0
        _assert_physics_invariants(sol, scenario)

    def test_15_minute_mtu_cadence(self) -> None:
        # 6 hours at 15-minute resolution = 24 steps.
        demand = (4.0,) * 8 + (8.0,) * 8 + (3.0,) * 8
        pv = (0.0,) * 8 + (6.0,) * 8 + (0.0,) * 8
        imp = (0.10,) * 8 + (0.30,) * 8 + (0.20,) * 8
        exp = (0.05,) * 24
        scenario = _make_scenario(
            demand=demand,
            pv=pv,
            import_prices=imp,
            export_prices=exp,
            cadence_minutes=15,
        )
        sol = MPCDispatch(prediction_horizon=12, control_step=1).solve(scenario)

        assert sol.status == OptimisationStatus.OPTIMAL
        assert sol.horizon_hours == 24
        _assert_physics_invariants(sol, scenario)

    def test_non_finite_price_raises_value_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bad_prices = (float("nan"),) + REFERENCE_IMPORT[1:]
        with pytest.raises(ValidationError, match="finite number"):
            _make_scenario(import_prices=bad_prices)

        # TimeSeries rejects NaN at construction and slicing rebuilds the series,
        # so bypass both to reach the MPC input guard.
        scenario = _make_scenario()
        assert scenario.forecasts.price is not None
        nan_price = scenario.forecasts.price.model_copy(update={"values": bad_prices})
        forecasts = scenario.forecasts.model_copy(update={"price": nan_price})
        monkeypatch.setattr(Scenario, "slice_forecasts", lambda self: forecasts)

        with pytest.raises(ValueError, match=r"price\[0\] must be finite"):
            MPCDispatch().solve(scenario)
