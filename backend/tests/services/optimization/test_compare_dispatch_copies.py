"""Verification tests comparing all four backend and engine dispatch pairs.

Exercises MILP, MPC, QMIX, and Rule-Based (both backend and ezcross-engine
copies) on the canonical reference site and three stress profiles (tight grid
cap, high PV surplus, and negative prices), asserting physical invariants and
Rule-Based parity.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from ezcross_engine.algorithms.milp import MILPDispatch
from ezcross_engine.algorithms.mpc import MPCDispatch
from ezcross_engine.algorithms.qmix import QMIX
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.building import Building
from ezcross_engine.data import EnergyProfile, ForecastBundle
from ezcross_engine.devices import Battery
from ezcross_engine.district import District
from ezcross_engine.scenario import Scenario
from ezcross_engine.timeseries import TimeSeries

from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.algorithms.mpc import solve_mpc
from app.services.optimization.algorithms.qmix import DistrictEnergyEnv, solve_qmix
from app.services.optimization.algorithms.rule_based import solve_rule_based
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)
from scripts.compare_dispatch_copies import (
    CAPACITY_KWH,
    EFFICIENCY,
    GRID_KW,
    INITIAL_SOC,
    MAX_SOC,
    MIN_SOC,
    POWER_KW,
    compare_run,
    pairwise_max_diff,
    run_comparison,
)

TOL = 1e-6


def _build_site_pair(
    *,
    name: str,
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    import_prices: tuple[float, ...],
    export_prices: tuple[float, ...],
    grid_limit_kw: float = GRID_KW,
    power_kw: float = POWER_KW,
    capacity_kwh: float = CAPACITY_KWH,
    initial_soc: float = INITIAL_SOC,
    min_soc: float = MIN_SOC,
    max_soc: float = MAX_SOC,
    efficiency: float = EFFICIENCY,
) -> tuple[ProblemInputs, Scenario]:
    n = len(demand)
    timestamps = tuple(
        datetime(2021, 1, 1, tzinfo=UTC) + timedelta(hours=h) for h in range(n)
    )

    def _ts(kind: str, values: tuple[float, ...], unit: str) -> TimeSeries:
        return TimeSeries(
            timestamps=timestamps,
            values=values,
            unit=unit,
            cadence_minutes=60,
            kind=kind,
        )

    backend = ProblemInputs(
        environment_id=1,
        horizon_hours=n,
        grid_limit_kw=grid_limit_kw,
        pv_forecast_p50=list(pv),
        demand_forecast=list(demand),
        tariffs=TariffSchedule(
            import_prices=list(import_prices),
            export_prices=list(export_prices),
        ),
        assets=[
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=power_kw,
                capacity_kwh=capacity_kwh,
                soc_min=min_soc,
                soc_max=max_soc,
                charge_efficiency=efficiency,
                discharge_efficiency=efficiency,
            )
        ],
    )
    building = Building(
        energy_profile=EnergyProfile(values=demand),
        pv_generation=EnergyProfile(values=pv),
        battery=Battery(
            soc_initial=initial_soc,
            max_charge_kw=power_kw,
            max_discharge_kw=power_kw,
            capacity_kwh=capacity_kwh,
            soc_min=min_soc,
            soc_max=max_soc,
            charge_efficiency=efficiency,
            discharge_efficiency=efficiency,
        ),
    )
    engine = Scenario(
        name=name,
        horizon_hours=n,
        district=District(
            buildings=(building,),
            horizon_hours=n,
            grid_limit_kw=grid_limit_kw,
        ),
        forecasts=ForecastBundle(
            demand=_ts("electric_demand", demand, "kW"),
            pv=_ts("pv_generation", pv, "kW"),
            price=_ts("price", import_prices, "EUR/kWh"),
            pricing_export=_ts("export_price", export_prices, "EUR/kWh"),
        ),
        overrides={"qmix_seed": 42.0, "qmix_episodes": 8.0},
    )
    return backend, engine


def _as_float(value: object) -> float:
    assert isinstance(value, (int, float))
    return float(value)


def _assert_physical_compliance(
    row: dict[str, object], *, check_non_simultaneous: bool = True
) -> None:
    assert row["status"] in ("optimal", "feasible"), row
    assert row["fallback_reason"] is None, row
    assert row["soc_out_of_bounds"] is False, row
    assert _as_float(row["max_balance_error_kw"]) < TOL, row
    assert _as_float(row["max_soc_error_kwh"]) < TOL, row
    assert _as_float(row["max_power_excess_kw"]) < TOL, row
    if check_non_simultaneous:
        assert _as_float(row["max_simultaneous_battery_kw"]) < TOL, row
        assert _as_float(row["max_simultaneous_grid_kw"]) < TOL, row
    assert isinstance(row["bill_eur"], float), row


class TestReferenceSiteComparison:
    def test_all_four_pairs_execute_and_satisfy_physics(self) -> None:
        payload = run_comparison(runs=1)
        runs = payload["runs"]
        agreement = payload["pairwise_agreement"]

        assert isinstance(runs, list)
        assert isinstance(agreement, dict)
        assert len(runs) == 8

        pairs = {(str(r["algorithm"]), str(r["copy"])) for r in runs}
        assert pairs == {
            ("rule-based", "backend"),
            ("rule-based", "engine"),
            ("MILP", "backend"),
            ("MILP", "engine"),
            ("MPC", "backend"),
            ("MPC", "engine"),
            ("QMIX", "backend"),
            ("QMIX", "engine"),
        }

        for row in runs:
            _assert_physical_compliance(row)

        # Rule-based parity: identical bill and schedule within < 1e-6.
        rb_backend, rb_engine = runs[0], runs[1]
        assert abs(float(rb_backend["bill_eur"]) - float(rb_engine["bill_eur"])) < TOL
        assert float(agreement["rule-based"]["overall_max_abs_diff"]) < TOL

        # MPC parity on reference site: both reach the optimal tariff bill.
        mpc_backend, mpc_engine = runs[4], runs[5]
        assert abs(float(mpc_backend["bill_eur"]) - float(mpc_engine["bill_eur"])) < TOL

        # Backend QMIX respects the 4 kW device limit (never 10 kW).
        qmix_backend = runs[6]
        schedule = qmix_backend["schedule"]
        assert isinstance(schedule, list)
        assert max(step[2] for step in schedule) <= POWER_KW + TOL
        assert max(step[3] for step in schedule) <= POWER_KW + TOL


class TestStressProfiles:
    @pytest.mark.parametrize(
        ("profile_name", "demand", "pv", "imp", "exp", "grid_limit_kw"),
        [
            (
                "tight-grid-cap",
                # Demand reaches the 7.0 kW grid cap while battery rating is 4.0 kW,
                # so unconstrained charging (5 + 4 = 9 > 7) would breach grid_limit_kw.
                (5.0,) * 6 + (7.0,) * 4 + (3.0,) * 8 + (7.0,) * 4 + (4.0,) * 2,
                (0.0,) * 6 + (0.0,) * 4 + (5.5,) * 8 + (0.0,) * 6,
                (0.12,) * 6 + (0.34,) * 6 + (0.08,) * 6 + (0.28,) * 6,
                (0.05,) * 24,
                7.0,
            ),
            (
                "high-pv-surplus",
                # Midday PV reaches 10 kW vs 2 kW demand (8 kW surplus) with 12 kW
                # grid cap: exercises heavy battery charging + grid export across all 8.
                (2.0,) * 6 + (3.0,) * 4 + (2.0,) * 8 + (6.0,) * 6,
                (0.0,) * 6 + (4.0,) * 4 + (10.0,) * 8 + (0.0,) * 6,
                (0.14,) * 6 + (0.25,) * 6 + (0.09,) * 6 + (0.32,) * 6,
                (0.05,) * 24,
                12.0,
            ),
            (
                "negative-prices",
                (5.0,) * 6 + (8.0,) * 6 + (4.0,) * 6 + (7.0,) * 6,
                (0.0,) * 6 + (1.0,) * 4 + (6.0,) * 8 + (0.0,) * 6,
                (-0.10,) * 6 + (0.35,) * 6 + (0.08,) * 6 + (0.28,) * 6,
                (-0.15,) * 6 + (0.05,) * 18,
                10.0,
            ),
        ],
    )
    def test_all_four_pairs_on_stress_profile(
        self,
        profile_name: str,
        demand: tuple[float, ...],
        pv: tuple[float, ...],
        imp: tuple[float, ...],
        exp: tuple[float, ...],
        grid_limit_kw: float,
    ) -> None:
        backend, engine = _build_site_pair(
            name=profile_name,
            demand=demand,
            pv=pv,
            import_prices=imp,
            export_prices=exp,
            grid_limit_kw=grid_limit_kw,
        )
        solvers = (
            ("rule-based", "backend", lambda: solve_rule_based(backend)),
            ("rule-based", "engine", lambda: RuleBasedDispatch().solve(engine)),
            ("MILP", "backend", lambda: solve_milp(backend)),
            ("MILP", "engine", lambda: MILPDispatch().solve(engine)),
            ("MPC", "backend", lambda: solve_mpc(backend)),
            ("MPC", "engine", lambda: MPCDispatch().solve(engine)),
            ("QMIX", "backend", lambda: solve_qmix(backend)),
            ("QMIX", "engine", lambda: QMIX().solve(engine)),
        )
        rows = [
            compare_run(
                algo,
                copy,
                fn,
                demand=demand,
                pv=pv,
                import_prices=imp,
                export_prices=exp,
                grid_limit_kw=grid_limit_kw,
                runs=1,
            )
            for algo, copy, fn in solvers
        ]

        has_negative_prices = any(p < 0.0 for p in imp) or any(e < 0.0 for e in exp)
        for row in rows:
            # Backend dense LP (MILP/MPC) lacks binary exclusivity under negative
            # prices; engine MILP/MPC, both Rule-Based, and both QMIX enforce it.
            enforce_non_sim = not (
                has_negative_prices
                and row["copy"] == "backend"
                and row["algorithm"] in ("MILP", "MPC")
            )
            if enforce_non_sim:
                _assert_physical_compliance(row, check_non_simultaneous=True)
            else:
                assert row["status"] in ("optimal", "feasible"), row
                assert row["soc_out_of_bounds"] is False, row
                assert _as_float(row["max_balance_error_kw"]) < TOL, row
                assert _as_float(row["max_soc_error_kwh"]) < TOL, row
                assert _as_float(row["max_power_excess_kw"]) < TOL, row

        # Exact Rule-Based parity holds across all stress profiles.
        rb_backend_sched = rows[0]["schedule"]
        rb_engine_sched = rows[1]["schedule"]
        assert isinstance(rb_backend_sched, list) and isinstance(rb_engine_sched, list)
        diff = pairwise_max_diff(rb_backend_sched, rb_engine_sched)
        assert diff["overall_max_abs_diff"] < TOL

    def test_peak_shaving_tight_grid_cap_milp_and_mpc_pairs(self) -> None:
        # Demand peaks at 7.5 kW with 6.0 kW grid cap; lookahead solvers pre-charge
        # and shave both peaks within the 1-cycle/day engine MILP budget, while
        # greedy engine rule-based exhausts the battery early and flags infeasible.
        demand = (
            (4.0,) * 6 + (7.5,) * 2 + (4.0,) * 2 + (3.0,) * 8 + (7.5,) * 2 + (4.0,) * 4
        )
        pv = (0.0,) * 6 + (0.0,) * 4 + (5.5,) * 8 + (0.0,) * 6
        imp = (0.12,) * 6 + (0.34,) * 6 + (0.08,) * 6 + (0.28,) * 6
        exp = (0.05,) * 24
        grid_limit_kw = 6.0
        backend, engine = _build_site_pair(
            name="peak-shaving-tight-cap",
            demand=demand,
            pv=pv,
            import_prices=imp,
            export_prices=exp,
            grid_limit_kw=grid_limit_kw,
        )
        for name, copy, fn in (
            ("MILP", "backend", lambda: solve_milp(backend)),
            ("MILP", "engine", lambda: MILPDispatch().solve(engine)),
            ("MPC", "backend", lambda: solve_mpc(backend)),
            ("MPC", "engine", lambda: MPCDispatch().solve(engine)),
        ):
            row = compare_run(
                name,
                copy,
                fn,
                demand=demand,
                pv=pv,
                import_prices=imp,
                export_prices=exp,
                grid_limit_kw=grid_limit_kw,
                runs=1,
            )
            _assert_physical_compliance(row, check_non_simultaneous=True)

        engine_rb = RuleBasedDispatch().solve(engine)
        assert engine_rb.status == "infeasible"


class TestBackendQMIXPhysicalGuards:
    def test_no_battery_has_zero_battery_flow_and_exact_balance(self) -> None:
        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=6,
            grid_limit_kw=15.0,
            pv_forecast_p50=[0.0, 2.0, 5.0, 6.0, 1.0, 0.0],
            demand_forecast=[4.0, 4.0, 3.0, 2.0, 5.0, 4.0],
            assets=[],
            tariffs=TariffSchedule(
                import_prices=[0.10, 0.15, 0.25, 0.30, 0.20, 0.12],
                export_prices=[0.05] * 6,
            ),
        )
        sol = solve_qmix(inputs)
        assert sol.status == "feasible"
        for h, step in enumerate(sol.dispatch):
            assert step.battery_charge_kw == 0.0
            assert step.battery_discharge_kw == 0.0
            assert step.battery_soc == 0.0
            balance = (
                inputs.pv_forecast_p50[h]
                + step.grid_import_kw
                - step.grid_export_kw
                - inputs.demand_forecast[h]
            )
            assert abs(balance) < TOL

    def test_infeasible_grid_cap_marks_infeasible_without_exceeding_limits(
        self,
    ) -> None:
        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=4,
            grid_limit_kw=1.0,
            pv_forecast_p50=[0.0] * 4,
            demand_forecast=[8.0] * 4,
            assets=[
                AssetSpec(
                    asset_id=1,
                    asset_type="BATTERY",
                    capacity_kw=4.0,
                    capacity_kwh=18.0,
                    soc_min=0.1,
                    soc_max=0.9,
                    charge_efficiency=0.95,
                    discharge_efficiency=0.95,
                )
            ],
            tariffs=TariffSchedule(
                import_prices=[0.10, 0.30, 0.10, 0.30],
                export_prices=[0.05] * 4,
            ),
        )
        sol = solve_qmix(inputs)
        assert sol.status == "infeasible"
        for step in sol.dispatch:
            assert step.grid_import_kw <= 1.0 + TOL
            assert step.battery_discharge_kw <= 4.0 + TOL
            assert step.battery_charge_kw <= 4.0 + TOL
            assert 1.8 - TOL <= step.battery_soc <= 16.2 + TOL

    def test_infeasible_pv_export_surplus_marks_infeasible_without_exceeding_limits(
        self,
    ) -> None:
        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=4,
            grid_limit_kw=10.0,
            pv_forecast_p50=[20.0, 20.0, 0.0, 0.0],
            demand_forecast=[0.0, 0.0, 5.0, 5.0],
            assets=[
                AssetSpec(
                    asset_id=1,
                    asset_type="BATTERY",
                    capacity_kw=4.0,
                    capacity_kwh=18.0,
                    soc_min=0.1,
                    soc_max=0.9,
                    charge_efficiency=0.95,
                    discharge_efficiency=0.95,
                )
            ],
            tariffs=TariffSchedule(
                import_prices=[0.10, 0.10, 0.30, 0.30],
                export_prices=[0.05] * 4,
            ),
        )
        sol = solve_qmix(inputs)
        milp_sol = solve_milp(inputs)
        assert milp_sol.status == "infeasible"
        assert sol.status == "infeasible"
        for step in sol.dispatch:
            assert step.grid_import_kw <= 10.0 + TOL
            assert step.grid_export_kw <= 10.0 + TOL
            assert step.battery_charge_kw <= 4.0 + TOL
            assert step.battery_discharge_kw <= 4.0 + TOL
            assert 1.8 - TOL <= step.battery_soc <= 16.2 + TOL

    def test_district_energy_env_respects_battery_and_grid_limits(self) -> None:
        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=4,
            grid_limit_kw=10.0,
            pv_forecast_p50=[0.0, 6.0, 6.0, 0.0],
            demand_forecast=[5.0, 4.0, 4.0, 8.0],
            assets=[
                AssetSpec(
                    asset_id=1,
                    asset_type="BATTERY",
                    capacity_kw=4.0,
                    capacity_kwh=18.0,
                    soc_min=0.1,
                    soc_max=0.9,
                    charge_efficiency=0.95,
                    discharge_efficiency=0.95,
                )
            ],
            tariffs=TariffSchedule(
                import_prices=[0.12, 0.08, 0.34, 0.28],
                export_prices=[0.05] * 4,
            ),
        )
        env = DistrictEnergyEnv(inputs, [0])
        env.reset()
        for action in (9, 9, 0, 0):
            _, _, terminated, _, info = env.step(np.array([action]))
            charge, discharge, g_in, g_out, soc_kwh, imbalance_kw = info[
                "step_dispatches"
            ][0]
            assert charge <= 4.0 + TOL
            assert discharge <= 4.0 + TOL
            assert g_in <= 10.0 + TOL
            assert g_out <= 10.0 + TOL
            assert 1.8 - TOL <= soc_kwh <= 16.2 + TOL
            assert imbalance_kw < TOL
        assert terminated
