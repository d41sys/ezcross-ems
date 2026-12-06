"""Compare current dispatch implementations without a database or private site data.

From backend/: uv run --no-sync python -m scripts.compare_dispatch_copies
"""

import json
import math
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

    backend = ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        grid_limit_kw=GRID_KW,
        pv_forecast_p50=list(PV),
        demand_forecast=list(DEMAND),
        tariffs=TariffSchedule(import_prices=list(IMPORT), export_prices=list(EXPORT)),
        assets=[
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=POWER_KW,
                capacity_kwh=CAPACITY_KWH,
                soc_min=MIN_SOC,
                soc_max=MAX_SOC,
                charge_efficiency=EFFICIENCY,
                discharge_efficiency=EFFICIENCY,
            )
        ],
    )
    building = Building(
        energy_profile=EnergyProfile(values=DEMAND),
        pv_generation=EnergyProfile(values=PV),
        battery=Battery(
            soc_initial=INITIAL_SOC,
            max_charge_kw=POWER_KW,
            max_discharge_kw=POWER_KW,
            capacity_kwh=CAPACITY_KWH,
            soc_min=MIN_SOC,
            soc_max=MAX_SOC,
            charge_efficiency=EFFICIENCY,
            discharge_efficiency=EFFICIENCY,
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


def pairwise_max_diff(schedule_a: Dispatch, schedule_b: Dispatch) -> dict[str, float]:
    """Return max absolute difference per column and across all 5 schedule fields."""
    columns = (
        "grid_import_kw",
        "grid_export_kw",
        "battery_charge_kw",
        "battery_discharge_kw",
        "soc_kwh",
    )
    diffs: dict[str, float] = {col: 0.0 for col in columns}
    for row_a, row_b in zip(schedule_a, schedule_b, strict=True):
        for idx, col in enumerate(columns):
            diffs[col] = max(diffs[col], abs(row_a[idx] - row_b[idx]))
    diffs["overall_max_abs_diff"] = max(diffs.values(), default=0.0)
    return diffs


def compare_run(
    algorithm: str,
    copy: str,
    solve: Callable[[], Solution | EngineSolution],
    *,
    demand: tuple[float, ...] = DEMAND,
    pv: tuple[float, ...] = PV,
    import_prices: tuple[float, ...] = IMPORT,
    export_prices: tuple[float, ...] = EXPORT,
    grid_limit_kw: float = GRID_KW,
    power_kw: float = POWER_KW,
    capacity_kwh: float = CAPACITY_KWH,
    initial_soc: float = INITIAL_SOC,
    min_soc: float = MIN_SOC,
    max_soc: float = MAX_SOC,
    efficiency: float = EFFICIENCY,
    runs: int = 3,
) -> dict[str, object]:
    report: dict[str, object] = {"algorithm": algorithm, "copy": copy}
    try:
        solve()  # Warm up one-time library initialization before timing.
    except NotImplementedError as exc:
        return {**report, "status": "not_implemented", "detail": str(exc)}

    elapsed: list[float] = []
    solution: Solution | EngineSolution | None = None
    for _ in range(max(1, runs)):
        start = perf_counter()
        solution = solve()
        elapsed.append((perf_counter() - start) * 1000)

    assert solution is not None

    if isinstance(solution, Solution):
        method = solution.metadata.get("status_detail") or solution.metadata.get(
            "solver"
        )
        fallback_reason = solution.metadata.get("fallback_reason")
    else:
        method = solution.metadata.solver
        fallback_reason = solution.metadata.extra_info.get("fallback_reason")
    schedule: Dispatch = [
        (
            step.grid_import_kw,
            step.grid_export_kw,
            step.battery_charge_kw,
            step.battery_discharge_kw,
            step.battery_soc,
        )
        for step in solution.dispatch
    ]
    cost_terms: list[float] = []
    max_balance_error = 0.0
    max_soc_error = 0.0
    max_power_excess = 0.0
    max_simultaneous_battery = 0.0
    max_simultaneous_grid = 0.0
    soc_out_of_bounds = False
    previous_soc = initial_soc * capacity_kwh
    for h, (grid_in, grid_out, charge, discharge, soc) in enumerate(schedule):
        cost_terms.append(grid_in * import_prices[h] - grid_out * export_prices[h])
        max_balance_error = max(
            max_balance_error,
            abs(pv[h] + grid_in - grid_out + discharge - charge - demand[h]),
        )
        max_soc_error = max(
            max_soc_error,
            abs(previous_soc + charge * efficiency - discharge / efficiency - soc),
        )
        max_power_excess = max(
            max_power_excess,
            charge - power_kw,
            discharge - power_kw,
            grid_in - grid_limit_kw,
            grid_out - grid_limit_kw,
        )
        max_simultaneous_battery = max(max_simultaneous_battery, min(charge, discharge))
        max_simultaneous_grid = max(max_simultaneous_grid, min(grid_in, grid_out))
        soc_out_of_bounds |= not (
            min_soc * capacity_kwh - TOLERANCE
            <= soc
            <= max_soc * capacity_kwh + TOLERANCE
        )
        previous_soc = soc
    cost = math.fsum(cost_terms)
    feasible = (
        len(schedule) == len(demand)
        and solution.status in ("optimal", "feasible")
        and not soc_out_of_bounds
        and max(
            max_balance_error,
            max_soc_error,
            max_power_excess,
            max_simultaneous_battery,
            max_simultaneous_grid,
        )
        <= TOLERANCE
    )
    return {
        **report,
        "status": str(solution.status),
        "method": method,
        "fallback_reason": fallback_reason,
        "runtime_ms": median(elapsed),
        "bill_eur": cost if feasible else None,
        "final_soc_kwh": schedule[-1][4] if schedule else None,
        "max_balance_error_kw": max_balance_error,
        "max_soc_error_kwh": max_soc_error,
        "max_power_excess_kw": max_power_excess,
        "max_simultaneous_battery_kw": max_simultaneous_battery,
        "max_simultaneous_grid_kw": max_simultaneous_grid,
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


def run_comparison(*, runs: int = 3) -> dict[str, object]:
    """Run all four dispatch pairs on the canonical reference site."""
    backend, engine = reference_site()
    results = [
        compare_run(
            "rule-based", "backend", lambda: solve_rule_based(backend), runs=runs
        ),
        compare_run(
            "rule-based",
            "engine",
            lambda: RuleBasedDispatch().solve(engine),
            runs=runs,
        ),
        compare_run("MILP", "backend", lambda: solve_milp(backend), runs=runs),
        compare_run("MILP", "engine", lambda: MILPDispatch().solve(engine), runs=runs),
        compare_run("MPC", "backend", lambda: solve_mpc(backend), runs=runs),
        compare_run("MPC", "engine", lambda: MPCDispatch().solve(engine), runs=runs),
        compare_run("QMIX", "backend", lambda: solve_qmix(backend), runs=runs),
        compare_run("QMIX", "engine", lambda: QMIX().solve(engine), runs=runs),
    ]
    agreement: dict[str, dict[str, float]] = {}
    for pair_idx in range(0, len(results), 2):
        backend_row = results[pair_idx]
        engine_row = results[pair_idx + 1]
        algo_name = str(backend_row["algorithm"])
        sched_a = backend_row["schedule"]
        sched_b = engine_row["schedule"]
        assert isinstance(sched_a, list) and isinstance(sched_b, list)
        agreement[algo_name] = pairwise_max_diff(sched_a, sched_b)
    return {"runs": results, "pairwise_agreement": agreement}


def main() -> None:
    payload = run_comparison()
    results = payload["runs"]
    assert isinstance(results, list)
    backend_rule, engine_rule = results[:2]
    backend_bill, engine_bill = backend_rule["bill_eur"], engine_rule["bill_eur"]
    assert isinstance(backend_bill, float) and isinstance(engine_bill, float)
    assert abs(backend_bill - engine_bill) < TOLERANCE
    print(json.dumps(payload, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
