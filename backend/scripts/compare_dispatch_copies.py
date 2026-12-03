"""Compare current dispatch implementations without a database or private site data.

From backend/: uv run --no-sync python -m scripts.compare_dispatch_copies
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from statistics import median
from time import perf_counter

from ezcross_engine.algorithms.milp import MILPDispatch
from ezcross_engine.algorithms.mpc import MPCDispatch
from ezcross_engine.algorithms.qmix import QMIX
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.building import Building
from ezcross_engine.data import EnergyProfile, ForecastBundle
from ezcross_engine.devices import Battery
from ezcross_engine.district import District
from ezcross_engine.results import Solution as EngineSolution
from ezcross_engine.scenario import Scenario
from ezcross_engine.timeseries import TimeSeries

from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.algorithms.mpc import solve_mpc
from app.services.optimization.algorithms.qmix import solve_qmix
from app.services.optimization.algorithms.rule_based import solve_rule_based
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

# Same public reference profile as the engine's battery scenario in test_algorithms.py.
DEMAND = (5.0,) * 6 + (9.0,) * 6 + (4.0,) * 6 + (8.0,) * 6
PV = (0.0,) * 6 + (1.0,) * 4 + (7.0,) * 8 + (0.0,) * 6
IMPORT = (0.12,) * 6 + (0.34,) * 6 + (0.08,) * 6 + (0.28,) * 6
EXPORT = (0.05,) * 24
GRID_KW = 10.0
POWER_KW = 4.0
CAPACITY_KWH = 18.0
INITIAL_SOC = 0.5
MIN_SOC = 0.1
MAX_SOC = 0.9
EFFICIENCY = 0.95
TOLERANCE = 1e-5


def reference_site() -> tuple[ProblemInputs, Scenario]:
    timestamps = tuple(
        datetime(2021, 1, 1, tzinfo=UTC) + timedelta(hours=h) for h in range(24)
    )

    def series(kind: str, values: tuple[float, ...], unit: str) -> TimeSeries:
        return TimeSeries(
            timestamps=timestamps,
            values=values,
            unit=unit,
            cadence_minutes=60,
            kind=kind,
        )

    battery = dict(
        capacity_kwh=CAPACITY_KWH,
        soc_min=MIN_SOC,
        soc_max=MAX_SOC,
        charge_efficiency=EFFICIENCY,
        discharge_efficiency=EFFICIENCY,
    )
    backend = ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        grid_limit_kw=GRID_KW,
        pv_forecast_p50=list(PV),
        demand_forecast=list(DEMAND),
        tariffs=TariffSchedule(import_prices=list(IMPORT), export_prices=list(EXPORT)),
        assets=[
            AssetSpec(asset_id=1, asset_type="BATTERY", capacity_kw=POWER_KW, **battery)
        ],
    )
    building = Building(
        energy_profile=EnergyProfile(values=DEMAND),
        pv_generation=EnergyProfile(values=PV),
        battery=Battery(
            soc_initial=INITIAL_SOC,
            max_charge_kw=POWER_KW,
            max_discharge_kw=POWER_KW,
            **battery,
        ),
    )
    engine = Scenario(
        name="reference-office",
        horizon_hours=24,
        district=District(
            buildings=(building,), horizon_hours=24, grid_limit_kw=GRID_KW
        ),
        forecasts=ForecastBundle(
            demand=series("electric_demand", DEMAND, "kW"),
            pv=series("pv_generation", PV, "kW"),
            price=series("price", IMPORT, "EUR/kWh"),
            pricing_export=series("export_price", EXPORT, "EUR/kWh"),
        ),
        overrides={"qmix_seed": 42.0, "qmix_episodes": 8.0},
    )
    return backend, engine


type Dispatch = list[tuple[float, float, float, float, float]]


def compare_run(
    algorithm: str, copy: str, solve: Callable[[], Solution | EngineSolution]
) -> dict[str, object]:
    report: dict[str, object] = {"algorithm": algorithm, "copy": copy}
    try:
        solve()  # Warm up one-time library initialization before timing.
    except NotImplementedError as exc:
        return {**report, "status": "not_implemented", "detail": str(exc)}

    elapsed: list[float] = []
    for _ in range(3):
        start = perf_counter()
        solution = solve()
        elapsed.append((perf_counter() - start) * 1000)

    if isinstance(solution, Solution):
        method = solution.metadata.get("status_detail") or solution.metadata.get(
            "solver"
        )
        fallback_reason = solution.metadata.get("fallback_reason")
    else:
        method = solution.metadata.solver
        fallback_reason = solution.metadata.extra_info.get("fallback_reason")
    raw_soc_is_fraction = method == "MVP_fallback_heuristic"
    schedule: Dispatch = [
        (
            step.grid_import_kw,
            step.grid_export_kw,
            step.battery_charge_kw,
            step.battery_discharge_kw,
            step.battery_soc * CAPACITY_KWH
            if raw_soc_is_fraction
            else step.battery_soc,
        )
        for step in solution.dispatch
    ]
    cost = 0.0
    max_balance_error = 0.0
    max_soc_error = 0.0
    max_power_excess = 0.0
    soc_out_of_bounds = False
    previous_soc = INITIAL_SOC * CAPACITY_KWH
    for h, (grid_in, grid_out, charge, discharge, soc) in enumerate(schedule):
        cost += grid_in * IMPORT[h] - grid_out * EXPORT[h]
        max_balance_error = max(
            max_balance_error,
            abs(PV[h] + grid_in - grid_out + discharge - charge - DEMAND[h]),
        )
        max_soc_error = max(
            max_soc_error,
            abs(previous_soc + charge * EFFICIENCY - discharge / EFFICIENCY - soc),
        )
        max_power_excess = max(
            max_power_excess,
            charge - POWER_KW,
            discharge - POWER_KW,
            grid_in - GRID_KW,
            grid_out - GRID_KW,
        )
        soc_out_of_bounds |= not (
            MIN_SOC * CAPACITY_KWH - TOLERANCE
            <= soc
            <= MAX_SOC * CAPACITY_KWH + TOLERANCE
        )
        previous_soc = soc
    feasible = (
        len(schedule) == len(DEMAND)
        and solution.status in ("optimal", "feasible")
        and not soc_out_of_bounds
        and max(max_balance_error, max_soc_error, max_power_excess) <= TOLERANCE
    )
    return {
        **report,
        "status": solution.status,
        "method": method,
        "fallback_reason": fallback_reason,
        "runtime_ms": median(elapsed),
        "bill_eur": cost if feasible else None,
        "max_balance_error_kw": max_balance_error,
        "max_soc_error_kwh": max_soc_error,
        "max_power_excess_kw": max_power_excess,
        "soc_out_of_bounds": soc_out_of_bounds,
        "schedule_columns": [
            "grid_import_kw",
            "grid_export_kw",
            "battery_charge_kw",
            "battery_discharge_kw",
            "soc_kwh",
        ],
        "schedule": schedule,
    }


def main() -> None:
    backend, engine = reference_site()
    results = [
        compare_run("rule-based", "backend", lambda: solve_rule_based(backend)),
        compare_run("rule-based", "engine", lambda: RuleBasedDispatch().solve(engine)),
        compare_run("MILP", "backend", lambda: solve_milp(backend)),
        compare_run("MILP", "engine", lambda: MILPDispatch().solve(engine)),
        compare_run("MPC", "backend", lambda: solve_mpc(backend)),
        compare_run(
            "MPC",
            "engine",
            lambda: MPCDispatch().solve(engine.district, engine.forecasts),
        ),
        compare_run("QMIX", "backend", lambda: solve_qmix(backend)),
        compare_run("QMIX", "engine", lambda: QMIX().solve(engine)),
    ]
    backend_rule, engine_rule = results[:2]
    backend_bill, engine_bill = backend_rule["bill_eur"], engine_rule["bill_eur"]
    assert isinstance(backend_bill, float) and isinstance(engine_bill, float)
    assert abs(backend_bill - engine_bill) < TOLERANCE
    print(json.dumps(results, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
