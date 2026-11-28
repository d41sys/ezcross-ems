from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd  # type: ignore[import-untyped]
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ComparisonStatus, ProfileKind
from app.repositories.algorithm_comparison import (
    get_algorithm_comparison,
    update_algorithm_comparison_results,
    update_algorithm_comparison_status,
)
from app.repositories.building_timeseries import get_building_timeseries

_ENGINE_ROOT = Path(__file__).resolve().parents[3] / "packages" / "ezcross-engine"
if not _ENGINE_ROOT.exists():
    raise RuntimeError(
        "ezcross-engine package is required at packages/ezcross-engine "
        "to run comparisons."
    )

if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from ezcross_engine import (  # noqa: E402
    Building,
    District,
    ForecastBundle,
    Scenario,
    TimeSeries,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile  # noqa: E402
from ezcross_engine.devices import Battery  # noqa: E402
from ezcross_engine.results import HourlyDispatch, Solution  # noqa: E402


def _hourly_index(year: int, horizon_hours: int = 8760) -> pd.DatetimeIndex:
    return pd.date_range(f"{year}-01-01 00:00:00", periods=horizon_hours, freq="h")


def _make_time_series(
    index: pd.DatetimeIndex,
    values: list[float],
    *,
    unit: str,
    kind: str,
) -> TimeSeries:
    return TimeSeries(
        timestamps=tuple(ts.to_pydatetime() for ts in index),
        values=tuple(float(value) for value in values),
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _build_battery(comparison: Any, *, soc_initial: float) -> Battery:
    return Battery(
        name=f"comparison-battery-{comparison.id}",
        capacity_kwh=comparison.bat_capacity_kwh,
        max_charge_kw=comparison.bat_power_kw,
        max_discharge_kw=comparison.bat_power_kw,
        soc_initial=soc_initial,
        soc_min=comparison.soc_min,
        soc_max=comparison.soc_max,
        charge_efficiency=comparison.charge_efficiency,
        discharge_efficiency=comparison.discharge_efficiency,
    )


def _build_scenario(
    comparison: Any,
    demand_values: list[float],
    pv_values: list[float],
    *,
    horizon_hours: int,
    start_offset_hours: int = 0,
    soc_initial: float | None = None,
    soc_terminal: float | None = None,
) -> Scenario:
    battery = _build_battery(
        comparison,
        soc_initial=comparison.soc_initial if soc_initial is None else soc_initial,
    )
    building = Building(
        name=f"building-{comparison.building_id}",
        energy_profile=EnergyProfile(values=tuple(float(v) for v in demand_values)),
        battery=battery,
    )
    district = District(
        name=f"comparison-{comparison.id}",
        buildings=(building,),
        horizon_hours=horizon_hours,
        grid_limit_kw=comparison.power_contract_kw,
    )
    full_index = _hourly_index(comparison.year, horizon_hours=len(demand_values))
    demand_ts = _make_time_series(
        full_index,
        demand_values,
        unit="kW",
        kind="electric_demand",
    )
    pv_ts = _make_time_series(
        full_index,
        pv_values,
        unit="kW",
        kind="pv_generation",
    )
    overrides = {"power_use_factor": 1.0}
    if soc_terminal is not None:
        overrides["soc_last"] = soc_terminal
    return Scenario(
        name=f"comparison-{comparison.id}",
        district=district,
        forecasts=ForecastBundle(demand=demand_ts, pv=pv_ts),
        horizon_hours=horizon_hours,
        start_offset_hours=start_offset_hours,
        overrides=overrides,
    )


def _dispatch_to_payload(
    dispatch: tuple[HourlyDispatch, ...],
    *,
    demand_values: list[float],
    pv_values: list[float],
) -> dict[str, list[float]]:
    return {
        "grid_import": [float(hour.grid_import_kw) for hour in dispatch],
        "grid_export": [float(hour.grid_export_kw) for hour in dispatch],
        "battery_charge": [float(hour.battery_charge_kw) for hour in dispatch],
        "battery_discharge": [float(hour.battery_discharge_kw) for hour in dispatch],
        "soc": [float(hour.battery_soc) for hour in dispatch],
        "pv": [float(value) for value in pv_values[: len(dispatch)]],
        "demand": [float(value) for value in demand_values[: len(dispatch)]],
    }


def _kpis_to_payload(solution: Solution) -> dict[str, float]:
    kpis = solution.kpis
    return {
        "import_kwh": float(kpis.grid_import_kwh),
        "export_kwh": float(kpis.grid_export_kwh),
        "peak_kw": float(kpis.peak_import_kw),
        "self_suff_pct": float(kpis.self_sufficiency_pct),
        "self_cons_pct": float(kpis.self_consumption_pct),
        "total_cost_eur": float(kpis.total_cost_eur),
        "pv_generation_kwh": float(kpis.pv_generation_kwh),
    }


def _run_rolling_milp(
    comparison: Any,
    demand_values: list[float],
    pv_values: list[float],
) -> tuple[dict[str, list[float]], dict[str, float], float]:
    horizon = comparison.mpc_horizon_hours
    step = comparison.mpc_step_hours
    total = len(demand_values)

    grid_import = [0.0] * total
    grid_export = [0.0] * total
    battery_charge = [0.0] * total
    battery_discharge = [0.0] * total
    soc = [comparison.soc_initial * comparison.bat_capacity_kwh] * total

    current_soc = comparison.soc_initial
    solve_time_s = 0.0

    for start in range(0, total, step):
        stop = min(start + horizon, total)
        scenario = _build_scenario(
            comparison,
            demand_values,
            pv_values,
            horizon_hours=stop - start,
            start_offset_hours=start,
            soc_initial=current_soc,
            soc_terminal=comparison.soc_initial,
        )
        started_at = time.perf_counter()
        solution = run_optimization(
            scenario,
            algorithm="milp",
            fallback_on_error=False,
        )
        solve_time_s += time.perf_counter() - started_at
        window_dispatch = solution.dispatch
        apply_steps = min(step, len(window_dispatch), total - start)
        for index in range(apply_steps):
            hour = window_dispatch[index]
            target = start + index
            grid_import[target] = float(hour.grid_import_kw)
            grid_export[target] = float(hour.grid_export_kw)
            battery_charge[target] = float(hour.battery_charge_kw)
            battery_discharge[target] = float(hour.battery_discharge_kw)
            soc[target] = float(hour.battery_soc)
        if apply_steps > 0:
            current_soc = soc[start + apply_steps - 1] / comparison.bat_capacity_kwh

    import_kwh = sum(grid_import)
    export_kwh = sum(grid_export)
    peak_kw = max(grid_import, default=0.0)
    pv_generation_kwh = sum(pv_values)
    demand_total = sum(demand_values)
    pv_used = max(0.0, pv_generation_kwh - export_kwh)
    self_cons_pct = (
        (pv_used / pv_generation_kwh * 100.0) if pv_generation_kwh > 0 else 0.0
    )
    self_suff_pct = (
        ((demand_total - import_kwh) / demand_total * 100.0)
        if demand_total > 0
        else 0.0
    )

    dispatch_payload = {
        "grid_import": grid_import,
        "grid_export": grid_export,
        "battery_charge": battery_charge,
        "battery_discharge": battery_discharge,
        "soc": soc,
        "pv": [float(value) for value in pv_values],
        "demand": [float(value) for value in demand_values],
    }
    kpi_payload = {
        "import_kwh": float(import_kwh),
        "export_kwh": float(export_kwh),
        "peak_kw": float(peak_kw),
        "self_suff_pct": float(self_suff_pct),
        "self_cons_pct": float(self_cons_pct),
        "total_cost_eur": 0.0,
        "pv_generation_kwh": float(pv_generation_kwh),
    }
    return dispatch_payload, kpi_payload, solve_time_s


async def run_comparison(comparison_id: int, db: AsyncSession) -> None:
    comparison = await get_algorithm_comparison(db, comparison_id)
    if comparison is None:
        raise ValueError(f"Comparison {comparison_id} not found")

    await update_algorithm_comparison_status(
        db,
        comparison,
        status=ComparisonStatus.RUNNING,
    )

    demand_ts = await get_building_timeseries(
        db,
        building_id=comparison.building_id,
        kind=ProfileKind.DEMAND,
        year=comparison.year,
    )
    pv_ts = await get_building_timeseries(
        db,
        building_id=comparison.building_id,
        kind=ProfileKind.PV,
        year=comparison.year,
    )
    if demand_ts is None or pv_ts is None:
        raise ValueError("Demand and PV profiles must exist before running comparison")

    demand_values = [float(value) for value in demand_ts.values]
    pv_values = [float(value) * comparison.pv_factor for value in pv_ts.values]

    annual_scenario = _build_scenario(
        comparison,
        demand_values,
        pv_values,
        horizon_hours=len(demand_values),
    )

    started_at = time.perf_counter()
    rule_based_solution = run_optimization(
        annual_scenario,
        algorithm="rule_based",
        fallback_on_error=False,
    )
    milp_solution = run_optimization(
        annual_scenario,
        algorithm="milp",
        fallback_on_error=True,
    )
    mpc_dispatch, mpc_kpis, mpc_solve_time = _run_rolling_milp(
        comparison,
        demand_values,
        pv_values,
    )
    total_solve_time = time.perf_counter() - started_at

    await update_algorithm_comparison_results(
        db,
        comparison,
        rule_based_dispatch=_dispatch_to_payload(
            rule_based_solution.dispatch,
            demand_values=demand_values,
            pv_values=pv_values,
        ),
        milp_dispatch=_dispatch_to_payload(
            milp_solution.dispatch,
            demand_values=demand_values,
            pv_values=pv_values,
        ),
        mpc_dispatch=mpc_dispatch,
        rule_based_kpis=_kpis_to_payload(rule_based_solution),
        milp_kpis=_kpis_to_payload(milp_solution),
        mpc_kpis=mpc_kpis,
        solve_time_s=float(total_solve_time + mpc_solve_time),
    )
