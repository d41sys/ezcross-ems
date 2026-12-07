from __future__ import annotations

import math
import time
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Protocol

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Scenario,
    TimeSeries,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.results import HourlyDispatch, Solution
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ComparisonStatus, ProfileKind
from app.repositories.algorithm_comparison import (
    get_algorithm_comparison,
    update_algorithm_comparison_results,
    update_algorithm_comparison_status,
)
from app.repositories.building_timeseries import get_building_timeseries


class _ComparisonConfig(Protocol):
    """Structural contract for comparison configuration records."""

    id: int
    building_id: int
    year: int
    pv_factor: float
    bat_capacity_kwh: float
    bat_power_kw: float
    soc_min: float
    soc_max: float
    soc_initial: float
    charge_efficiency: float
    discharge_efficiency: float
    power_contract_kw: float
    mpc_horizon_hours: int
    mpc_step_hours: int


def _require_finite_float(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{field_name} must be a finite number")
    return numeric


def _require_positive_int(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _validate_comparison_config(comparison: _ComparisonConfig) -> None:
    year = _require_positive_int(comparison.year, "year")
    if year > 9999:
        raise ValueError("year must be between 1 and 9999")

    pv_factor = _require_finite_float(comparison.pv_factor, "pv_factor")
    if pv_factor < 0.0:
        raise ValueError("pv_factor must be non-negative")

    bat_capacity_kwh = _require_finite_float(
        comparison.bat_capacity_kwh, "bat_capacity_kwh"
    )
    if bat_capacity_kwh <= 0.0:
        raise ValueError("bat_capacity_kwh must be positive")

    bat_power_kw = _require_finite_float(comparison.bat_power_kw, "bat_power_kw")
    if bat_power_kw <= 0.0:
        raise ValueError("bat_power_kw must be positive")

    soc_min = _require_finite_float(comparison.soc_min, "soc_min")
    soc_max = _require_finite_float(comparison.soc_max, "soc_max")
    soc_initial = _require_finite_float(comparison.soc_initial, "soc_initial")
    if not (0.0 <= soc_min <= soc_initial <= soc_max <= 1.0):
        raise ValueError(
            "SoC bounds must satisfy 0.0 <= soc_min <= soc_initial <= soc_max <= 1.0"
        )

    charge_eff = _require_finite_float(
        comparison.charge_efficiency, "charge_efficiency"
    )
    discharge_eff = _require_finite_float(
        comparison.discharge_efficiency, "discharge_efficiency"
    )
    if not (0.0 < charge_eff <= 1.0) or not (0.0 < discharge_eff <= 1.0):
        raise ValueError(
            "charge_efficiency and discharge_efficiency must be in (0.0, 1.0]"
        )

    power_contract_kw = _require_finite_float(
        comparison.power_contract_kw, "power_contract_kw"
    )
    if power_contract_kw <= 0.0:
        raise ValueError("power_contract_kw must be positive")

    _require_positive_int(comparison.mpc_horizon_hours, "mpc_horizon_hours")
    _require_positive_int(comparison.mpc_step_hours, "mpc_step_hours")


def _validate_profile_series(
    values: Sequence[float],
    field_name: str,
) -> list[float]:
    if len(values) == 0:
        raise ValueError(f"{field_name} profile must not be empty")
    validated: list[float] = []
    for index, raw_value in enumerate(values):
        numeric = _require_finite_float(raw_value, f"{field_name}[{index}]")
        if numeric < 0.0:
            raise ValueError(f"{field_name}[{index}] must be non-negative")
        validated.append(numeric)
    return validated


def _hourly_index(year: int, horizon_hours: int = 8760) -> tuple[datetime, ...]:
    validated_year = _require_positive_int(year, "year")
    if validated_year > 9999:
        raise ValueError("year must be between 1 and 9999")
    validated_hours = _require_positive_int(horizon_hours, "horizon_hours")
    start = datetime(validated_year, 1, 1, 0, 0, 0)
    return tuple(start + timedelta(hours=offset) for offset in range(validated_hours))


def _make_time_series(
    index: Sequence[datetime],
    values: Sequence[float],
    *,
    unit: str,
    kind: str,
) -> TimeSeries:
    if len(values) == 0:
        raise ValueError(f"{kind} time series must not be empty")
    if len(index) != len(values):
        raise ValueError(
            f"{kind} timestamps length ({len(index)}) must match values length "
            f"({len(values)})"
        )
    validated_values = tuple(
        _require_finite_float(value, f"{kind}[{idx}]")
        for idx, value in enumerate(values)
    )
    return TimeSeries(
        timestamps=tuple(index),
        values=validated_values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _build_battery(comparison: _ComparisonConfig, *, soc_initial: float) -> Battery:
    _validate_comparison_config(comparison)
    validated_soc = _require_finite_float(soc_initial, "soc_initial")
    if not (0.0 <= validated_soc <= 1.0):
        raise ValueError("soc_initial must be within [0.0, 1.0]")
    return Battery(
        name=f"comparison-battery-{comparison.id}",
        capacity_kwh=float(comparison.bat_capacity_kwh),
        max_charge_kw=float(comparison.bat_power_kw),
        max_discharge_kw=float(comparison.bat_power_kw),
        soc_initial=validated_soc,
        soc_min=float(comparison.soc_min),
        soc_max=float(comparison.soc_max),
        charge_efficiency=float(comparison.charge_efficiency),
        discharge_efficiency=float(comparison.discharge_efficiency),
    )


def _build_scenario(
    comparison: _ComparisonConfig,
    demand_values: Sequence[float],
    pv_values: Sequence[float],
    *,
    horizon_hours: int,
    start_offset_hours: int = 0,
    soc_initial: float | None = None,
    soc_terminal: float | None = None,
) -> Scenario:
    _validate_comparison_config(comparison)
    validated_demand = _validate_profile_series(demand_values, "demand")
    validated_pv = _validate_profile_series(pv_values, "pv")
    if len(validated_demand) != len(validated_pv):
        raise ValueError(
            f"Demand ({len(validated_demand)}) and PV ({len(validated_pv)}) "
            "profiles must have equal length"
        )
    validated_horizon = _require_positive_int(horizon_hours, "horizon_hours")
    if (
        isinstance(start_offset_hours, bool)
        or not isinstance(start_offset_hours, int)
        or start_offset_hours < 0
    ):
        raise ValueError("start_offset_hours must be a non-negative integer")
    if start_offset_hours + validated_horizon > len(validated_demand):
        raise ValueError(
            "start_offset_hours + horizon_hours exceeds available profile length"
        )

    battery = _build_battery(
        comparison,
        soc_initial=(
            float(comparison.soc_initial) if soc_initial is None else soc_initial
        ),
    )
    building = Building(
        name=f"building-{comparison.building_id}",
        energy_profile=EnergyProfile(values=tuple(validated_demand)),
        battery=battery,
    )
    district = District(
        name=f"comparison-{comparison.id}",
        buildings=(building,),
        horizon_hours=validated_horizon,
        grid_limit_kw=float(comparison.power_contract_kw),
    )
    full_index = _hourly_index(comparison.year, horizon_hours=len(validated_demand))
    demand_ts = _make_time_series(
        full_index,
        validated_demand,
        unit="kW",
        kind="electric_demand",
    )
    pv_ts = _make_time_series(
        full_index,
        validated_pv,
        unit="kW",
        kind="pv_generation",
    )
    overrides: dict[str, Any] = {"power_use_factor": 1.0}
    if soc_terminal is not None:
        validated_terminal = _require_finite_float(soc_terminal, "soc_terminal")
        if not (0.0 <= validated_terminal <= 1.0):
            raise ValueError("soc_terminal must be within [0.0, 1.0]")
        overrides["soc_last"] = validated_terminal
    return Scenario(
        name=f"comparison-{comparison.id}",
        district=district,
        forecasts=ForecastBundle(demand=demand_ts, pv=pv_ts),
        horizon_hours=validated_horizon,
        start_offset_hours=start_offset_hours,
        overrides=overrides,
    )


def _dispatch_to_payload(
    dispatch: Sequence[HourlyDispatch],
    *,
    demand_values: Sequence[float],
    pv_values: Sequence[float],
) -> dict[str, list[float]]:
    if len(dispatch) == 0:
        raise ValueError("Optimization returned an empty dispatch schedule")
    if len(dispatch) > len(demand_values) or len(dispatch) > len(pv_values):
        raise ValueError(
            "Optimization dispatch length exceeds input demand/PV profile length"
        )
    count = len(dispatch)
    return {
        "grid_import": [
            _require_finite_float(hour.grid_import_kw, f"grid_import[{idx}]")
            for idx, hour in enumerate(dispatch)
        ],
        "grid_export": [
            _require_finite_float(hour.grid_export_kw, f"grid_export[{idx}]")
            for idx, hour in enumerate(dispatch)
        ],
        "battery_charge": [
            _require_finite_float(hour.battery_charge_kw, f"battery_charge[{idx}]")
            for idx, hour in enumerate(dispatch)
        ],
        "battery_discharge": [
            _require_finite_float(
                hour.battery_discharge_kw, f"battery_discharge[{idx}]"
            )
            for idx, hour in enumerate(dispatch)
        ],
        "soc": [
            _require_finite_float(hour.battery_soc, f"soc[{idx}]")
            for idx, hour in enumerate(dispatch)
        ],
        "pv": [
            _require_finite_float(value, f"pv[{idx}]")
            for idx, value in enumerate(pv_values[:count])
        ],
        "demand": [
            _require_finite_float(value, f"demand[{idx}]")
            for idx, value in enumerate(demand_values[:count])
        ],
    }


def _kpis_to_payload(solution: Solution) -> dict[str, float]:
    kpis = solution.kpis
    return {
        "import_kwh": _require_finite_float(kpis.grid_import_kwh, "import_kwh"),
        "export_kwh": _require_finite_float(kpis.grid_export_kwh, "export_kwh"),
        "peak_kw": _require_finite_float(kpis.peak_import_kw, "peak_kw"),
        "self_suff_pct": _clamp(
            _require_finite_float(kpis.self_sufficiency_pct, "self_suff_pct"),
            0.0,
            100.0,
        ),
        "self_cons_pct": _clamp(
            _require_finite_float(kpis.self_consumption_pct, "self_cons_pct"),
            0.0,
            100.0,
        ),
        "total_cost_eur": _require_finite_float(kpis.total_cost_eur, "total_cost_eur"),
        "pv_generation_kwh": _require_finite_float(
            kpis.pv_generation_kwh, "pv_generation_kwh"
        ),
    }


def _run_rolling_milp(
    comparison: _ComparisonConfig,
    demand_values: Sequence[float],
    pv_values: Sequence[float],
) -> tuple[dict[str, list[float]], dict[str, float], float]:
    _validate_comparison_config(comparison)
    validated_demand = _validate_profile_series(demand_values, "demand")
    validated_pv = _validate_profile_series(pv_values, "pv")
    if len(validated_demand) != len(validated_pv):
        raise ValueError(
            f"Demand ({len(validated_demand)}) and PV ({len(validated_pv)}) "
            "profiles must have equal length"
        )

    horizon = comparison.mpc_horizon_hours
    step = comparison.mpc_step_hours
    total = len(validated_demand)
    bat_capacity_kwh = float(comparison.bat_capacity_kwh)

    grid_import = [0.0] * total
    grid_export = [0.0] * total
    battery_charge = [0.0] * total
    battery_discharge = [0.0] * total
    soc = [float(comparison.soc_initial) * bat_capacity_kwh] * total

    current_soc = float(comparison.soc_initial)
    solve_time_s = 0.0

    for start in range(0, total, step):
        stop = min(start + horizon, total)
        scenario = _build_scenario(
            comparison,
            validated_demand,
            validated_pv,
            horizon_hours=stop - start,
            start_offset_hours=start,
            soc_initial=current_soc,
            soc_terminal=float(comparison.soc_initial),
        )
        started_at = time.perf_counter()
        solution = run_optimization(
            scenario,
            algorithm="milp",
            fallback_on_error=False,
        )
        solve_time_s += max(0.0, time.perf_counter() - started_at)
        window_dispatch = solution.dispatch
        apply_steps = min(step, len(window_dispatch), total - start)
        if apply_steps == 0:
            raise RuntimeError(
                f"Rolling MILP returned an empty dispatch at offset {start}"
            )
        for index in range(apply_steps):
            hour = window_dispatch[index]
            target = start + index
            grid_import[target] = _require_finite_float(
                hour.grid_import_kw, f"mpc.grid_import[{target}]"
            )
            grid_export[target] = _require_finite_float(
                hour.grid_export_kw, f"mpc.grid_export[{target}]"
            )
            battery_charge[target] = _require_finite_float(
                hour.battery_charge_kw, f"mpc.battery_charge[{target}]"
            )
            battery_discharge[target] = _require_finite_float(
                hour.battery_discharge_kw, f"mpc.battery_discharge[{target}]"
            )
            soc[target] = _require_finite_float(hour.battery_soc, f"mpc.soc[{target}]")

        next_soc_fraction = soc[start + apply_steps - 1] / bat_capacity_kwh
        current_soc = _clamp(
            _require_finite_float(next_soc_fraction, "mpc.current_soc"),
            float(comparison.soc_min),
            float(comparison.soc_max),
        )

    import_kwh = _require_finite_float(sum(grid_import), "mpc.import_kwh")
    export_kwh = _require_finite_float(sum(grid_export), "mpc.export_kwh")
    peak_kw = _require_finite_float(max(grid_import, default=0.0), "mpc.peak_kw")
    pv_generation_kwh = _require_finite_float(
        sum(validated_pv), "mpc.pv_generation_kwh"
    )
    demand_total = _require_finite_float(sum(validated_demand), "mpc.demand_total")
    pv_used = max(0.0, pv_generation_kwh - export_kwh)
    self_cons_pct = (
        _clamp(pv_used / pv_generation_kwh * 100.0, 0.0, 100.0)
        if pv_generation_kwh > 0.0
        else 0.0
    )
    self_suff_pct = (
        _clamp((demand_total - import_kwh) / demand_total * 100.0, 0.0, 100.0)
        if demand_total > 0.0
        else 0.0
    )

    dispatch_payload: dict[str, list[float]] = {
        "grid_import": list(grid_import),
        "grid_export": list(grid_export),
        "battery_charge": list(battery_charge),
        "battery_discharge": list(battery_discharge),
        "soc": list(soc),
        "pv": list(validated_pv),
        "demand": list(validated_demand),
    }
    kpi_payload: dict[str, float] = {
        "import_kwh": import_kwh,
        "export_kwh": export_kwh,
        "peak_kw": peak_kw,
        "self_suff_pct": self_suff_pct,
        "self_cons_pct": self_cons_pct,
        "total_cost_eur": 0.0,
        "pv_generation_kwh": pv_generation_kwh,
    }
    return dispatch_payload, kpi_payload, float(solve_time_s)


async def run_comparison(comparison_id: int, db: AsyncSession) -> None:
    comparison = await get_algorithm_comparison(db, comparison_id)
    if comparison is None:
        raise ValueError(f"Comparison {comparison_id} not found")

    _validate_comparison_config(comparison)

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

    demand_values = _validate_profile_series(demand_ts.values, "demand")
    raw_pv_values = _validate_profile_series(pv_ts.values, "pv")
    pv_factor = _require_finite_float(comparison.pv_factor, "pv_factor")
    pv_values = [
        _require_finite_float(value * pv_factor, f"scaled_pv[{idx}]")
        for idx, value in enumerate(raw_pv_values)
    ]
    if len(demand_values) != len(pv_values):
        raise ValueError(
            f"Demand ({len(demand_values)}) and PV ({len(pv_values)}) "
            "profiles must have equal length"
        )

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
    mpc_dispatch, mpc_kpis, _ = _run_rolling_milp(
        comparison,
        demand_values,
        pv_values,
    )
    total_solve_time = max(0.0, time.perf_counter() - started_at)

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
        solve_time_s=_require_finite_float(total_solve_time, "solve_time_s"),
    )
