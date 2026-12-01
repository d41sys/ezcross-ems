"""Orchestration service for TROEF environment runs.

Wires together:
  - EnvironmentRun repository (load run, update status/results)
  - TROEF input mapper     (metadata + simulation row → runtime params)
  - TROEF solver           (dispatch 365 days)
  - KPI suite              (SC, SS, BESS, FP, Cap, Cost)

Keeps this path completely separate from the existing scenario/strategy
simulation system so that they never share state or task queues.

All external I/O is async; pure calculation helpers are synchronous.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from ezcross_engine import Building as EngineBuilding
from ezcross_engine import (
    District,
    ForecastBundle,
    Scenario,
    TimeSeries,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ProfileKind, SimulationStatus
from app.repositories import building as building_repo
from app.repositories import building_timeseries as timeseries_repo
from app.repositories import environment_run as run_repo
from app.services.calculations.troef_building_kpis import KpiResult, compute_kpis
from app.services.calculations.troef_building_solver import SolverParams, solve_year
from app.services.troef.building_inputs import map_metadata_to_runtime_input
from app.services.troef.lec_runner import TROEF_LEC_ALGORITHM, execute_lec_run

logger = logging.getLogger(__name__)

# Type alias for an injectable CSV loader (path → 8760-length numpy array).
CsvLoader = Callable[[str], np.ndarray]

AI_DISPATCH_ALGORITHMS = {"ai_dispatch", "ai dispatch"}
DEFAULT_IMPORT_PRICE_EUR_KWH = 0.25
DEFAULT_EXPORT_PRICE_EUR_KWH = 0.08


def _default_csv_loader(path: str) -> np.ndarray:
    """Load a single-column hourly CSV and return an 8760 float array.

    Expects the file to have one numeric column (kWh or kW per hour).
    Timestamped sub-hourly files are resampled to hourly means, then padded
    or clipped to 8760 points.
    """
    import pandas as pd  # type: ignore[import-untyped]

    df = pd.read_csv(path, header=0)
    if df.empty:
        return np.zeros(8760)

    first_col = df.columns[0]
    value_cols = [col for col in df.columns[1:] if col.lower() != "currency"]
    value_col = value_cols[0] if value_cols else first_col
    series = pd.to_numeric(df[value_col], errors="coerce").fillna(0.0)

    timestamps = pd.to_datetime(df[first_col], errors="coerce")
    valid_timestamps = timestamps.notna()
    if valid_timestamps.mean() > 0.8 and timestamps[valid_timestamps].nunique() > 1:
        indexed = pd.Series(
            series[valid_timestamps].to_numpy(dtype=float),
            index=timestamps[valid_timestamps],
        )
        series = indexed.sort_index().resample("h").mean().fillna(0.0)

    arr: np.ndarray = np.asarray(series.values, dtype=float)
    if len(arr) >= 8760:
        return arr[:8760]
    # Pad with zeros if shorter than a full year
    padded = np.zeros(8760)
    padded[: len(arr)] = arr
    return padded


def _is_ai_dispatch_algorithm(algorithm: str) -> bool:
    return algorithm.strip().lower() in AI_DISPATCH_ALGORITHMS


# ---------------------------------------------------------------------------
# Public entry-point
# ---------------------------------------------------------------------------


async def run_environment_run(
    run_id: int,
    db: AsyncSession,
    *,
    csv_loader: CsvLoader | None = None,
) -> None:
    """Execute a TROEF environment run end-to-end and persist results.

    Args:
        run_id: Primary key of the EnvironmentRun to execute.
        db: Async SQLAlchemy session.
        csv_loader: Optional injectable loader for CSV profiles. Defaults to
            _default_csv_loader (reads from disk). Inject a mock in tests.

    The run's status field transitions:  PENDING → RUNNING → COMPLETED / FAILED.
    Results are written to result_summary as a JSON-serialisable dict keyed by
    simulation row id.
    """
    loader = csv_loader or _default_csv_loader

    run = await run_repo.get_environment_run(db, run_id)
    if run is None:
        raise ValueError(f"EnvironmentRun {run_id} not found")

    await run_repo.update_environment_run_status(
        db, run, status=SimulationStatus.RUNNING
    )

    try:
        result_summary = await _execute_run(run, db, loader)
    except Exception as exc:
        logger.exception("EnvironmentRun %d failed: %s", run_id, exc)
        await run_repo.update_environment_run_status(
            db,
            run,
            status=SimulationStatus.FAILED,
            error_message=str(exc),
        )
        return

    await run_repo.update_environment_run_results(
        db,
        run,
        result_summary=result_summary,
        status=SimulationStatus.COMPLETED,
    )
    logger.info("EnvironmentRun %d completed successfully", run_id)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _run_scope(metadata: dict[str, Any]) -> tuple[str, int] | None:
    """Explicit (kind, id) target of a run; None for legacy unscoped runs."""
    scope = metadata.get("scope")
    if scope is None:
        return None
    if not isinstance(scope, dict):
        raise ValueError("Run scope must be an object")
    kind = scope.get("kind")
    target_id = scope.get("id")
    if (
        kind not in ("building", "community")
        or not isinstance(target_id, int)
        or isinstance(target_id, bool)
    ):
        raise ValueError("Run scope must be a building or community with an integer id")
    return kind, target_id


def _check_row_scope(
    row: dict[str, Any], kind: str, target_id: int, row_id: str, *, require: bool
) -> None:
    """A row stamped for another target must not run under this one."""
    row_kind = row.get("scopeKind")
    raw_id = row.get("scopeId")
    if row_kind is None and raw_id is None:
        if require:
            raise ValueError(
                f"Simulation row {row_id!r} has no target; expected {kind} {target_id}"
            )
        return
    row_target: int | None
    try:
        row_target = int(raw_id)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        row_target = None
    if row_kind != kind or row_target != target_id:
        raise ValueError(
            f"Simulation row {row_id!r} targets {row_kind} {raw_id},"
            f" not {kind} {target_id}"
        )


def _validate_community_scope(
    scope: tuple[str, int],
    metadata: dict[str, Any],
    rows: dict[str, dict[str, Any]],
    selected_ids: list[str],
) -> None:
    """An explicitly scoped LEC run must target exactly the LEC it dispatches."""
    kind, target_id = scope
    if kind != "community":
        raise ValueError(
            f"'{TROEF_LEC_ALGORITHM}' runs a community; scope is {kind} {target_id}"
        )
    try:
        lec_id = int(metadata.get("lec_id"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        lec_id = None
    if lec_id != target_id:
        raise ValueError(
            f"Run scope community {target_id} does not match lec_id"
            f" {metadata.get('lec_id')}"
        )
    for row_id in selected_ids:
        if row_id in rows:
            _check_row_scope(rows[row_id], kind, target_id, row_id, require=True)


async def _load_scoped_profiles(
    db: AsyncSession, building_id: int, year: int
) -> tuple[np.ndarray, np.ndarray]:
    """Stored hourly demand and PV of one building; never falls back to defaults."""
    arrays: list[np.ndarray] = []
    for kind in (ProfileKind.DEMAND, ProfileKind.PV):
        series = await timeseries_repo.get_building_timeseries(
            db, building_id=building_id, kind=kind, year=year
        )
        label = "demand" if kind == ProfileKind.DEMAND else "PV"
        if series is None:
            raise ValueError(
                f"Building {building_id} has no {label} profile for {year};"
                " upload it before running"
            )
        values = np.asarray(series.values, dtype=float)
        if values.shape != (8760,):
            raise ValueError(
                f"Building {building_id} {label} profile for {year} must have"
                f" 8760 hourly values, found {values.size}"
            )
        arrays.append(values)
    return arrays[0], arrays[1]


async def _execute_run(run: Any, db: AsyncSession, loader: CsvLoader) -> dict[str, Any]:
    """Run the solver for each selected simulation row and collect KPIs."""
    metadata: dict[str, Any] = run.input_metadata_snapshot or {}
    scope = _run_scope(metadata)
    simulation_rows: list[dict[str, Any]] = [
        r for r in (metadata.get("simulation_rows") or []) if isinstance(r, dict)
    ]
    row_by_id: dict[str, dict[str, Any]] = {
        str(r.get("id", "")): r for r in simulation_rows
    }
    selected_ids: list[str] = list(run.selected_simulation_ids or [])

    if run.algorithm == TROEF_LEC_ALGORITHM:
        if scope is not None:
            _validate_community_scope(scope, metadata, row_by_id, selected_ids)
        return await execute_lec_run(run, db)

    if not selected_ids:
        raise ValueError(
            "No simulation rows selected — cannot execute run with empty"
            " selected_simulation_ids"
        )

    building_id: int | None = None
    if scope is not None:
        if scope[0] == "community":
            raise ValueError(
                f"Community scope requires the '{TROEF_LEC_ALGORITHM}' algorithm"
            )
        building_id = scope[1]
        building = await building_repo.get_building(db, building_id)
        if building is None or building.environment_id != run.environment_id:
            raise ValueError(
                f"Building {building_id} does not belong to"
                f" environment {run.environment_id}"
            )

    by_simulation_id: dict[str, Any] = {}
    profiles_by_year: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    for row_id in selected_ids:
        row = row_by_id.get(row_id)
        if row is None:
            logger.warning(
                "Simulation row %r not found in metadata snapshot — skipping", row_id
            )
            continue

        profiles: tuple[np.ndarray, np.ndarray] | None = None
        if building_id is not None:
            _check_row_scope(row, "building", building_id, row_id, require=False)
            year = map_metadata_to_runtime_input(
                environment_id=run.environment_id,
                simulation_row=row,
                metadata=metadata,
            ).sim_year
            if year not in profiles_by_year:
                profiles_by_year[year] = await _load_scoped_profiles(
                    db, building_id, year
                )
            profiles = profiles_by_year[year]

        if _is_ai_dispatch_algorithm(run.algorithm):
            kpi_dict = _solve_single_row_ai(
                run.environment_id,
                row_id,
                row,
                metadata,
                loader,
                profiles,
            )
        else:
            kpi_dict = _solve_single_row(
                run.environment_id,
                row_id,
                row,
                metadata,
                loader,
                profiles,
            )
        by_simulation_id[row_id] = kpi_dict

    # TROEF format: { [simId]: { kpis, series, hidden_fields } }
    # (frontend extractTroefSimResult expects this shape)
    return by_simulation_id


def _solve_single_row(
    environment_id: int,
    row_id: str,
    row: dict[str, Any],
    metadata: dict[str, Any],
    loader: CsvLoader,
    profiles: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict[str, Any]:
    """Map metadata to runtime params, solve the year, and return KPI dict."""
    runtime = map_metadata_to_runtime_input(
        environment_id=environment_id,
        simulation_row=row,
        metadata=metadata,
    )

    demand, pv_raw = profiles or (
        loader(runtime.demand_csv_path),
        loader(runtime.pv_csv_path),
    )
    pv = pv_raw * runtime.pv_factor

    params = SolverParams(
        pv_factor=runtime.pv_factor,
        bat_factor=runtime.bat_factor,
        bat_cycle=runtime.bat_cycle,
        soc_max=runtime.soc_max / 100.0 if runtime.soc_max > 1.0 else runtime.soc_max,
        soc_min=runtime.soc_min / 100.0 if runtime.soc_min > 1.0 else runtime.soc_min,
        soc_last=runtime.soc_last / 100.0
        if runtime.soc_last > 1.0
        else runtime.soc_last,
        sim_power_use=runtime.sim_power_use / 100.0
        if runtime.sim_power_use > 1.0
        else runtime.sim_power_use,
        sim_power_contract=runtime.sim_power_contract,
        bat_cap=runtime.bat_cap,
        bat_lim_rate=runtime.bat_lim_rate,
        bat_ch_eff=runtime.bat_ch_eff,
        bat_disch_eff=runtime.bat_disch_eff,
    )

    results = solve_year(demand, pv, params)

    bat_cap_kwh = runtime.bat_cap * runtime.bat_factor
    kpis = compute_kpis(demand, pv, results, bat_cap_kwh=bat_cap_kwh)
    assert isinstance(kpis, KpiResult), "Legacy compute_kpis call must return KpiResult"

    # Concatenate the 365 daily dispatch arrays into 8760-length year arrays
    b_ch = np.concatenate([r.B_ch_est for r in results])
    b_dis = np.concatenate([r.B_dis_est for r in results])
    soc = np.concatenate([r.SOC for r in results])
    p_imp = np.concatenate([r.P_imp for r in results])
    p_exp = np.concatenate([r.P_exp for r in results])
    net = p_imp - p_exp

    def _r2(arr: np.ndarray) -> list[float]:
        return [round(float(v), 2) for v in arr]

    return {
        "kpis": {
            "sc": round(kpis.SC, 4),
            "ss": round(kpis.SS, 4),
            "bess": round(kpis.BESS, 4),
            "fp": round(kpis.FP, 4),
            "cap": round(kpis.Cap, 2),
            "cost": round(kpis.Cost, 2),
        },
        "series": {
            "demand": _r2(demand),
            "pv": _r2(pv),
            "grid_import": _r2(p_imp),
            "grid_export": _r2(p_exp),
            "battery_charge": _r2(b_ch),
            "battery_discharge": _r2(b_dis),
            "soc": _r2(soc),
            "net_load": _r2(net),
        },
        "hidden_fields": {},
    }


def _normalise_fraction(value: float) -> float:
    return value / 100.0 if value > 1.0 else value


def _engine_series(
    *,
    kind: str,
    values: np.ndarray,
    unit: str,
    year: int,
) -> TimeSeries:
    start = datetime(year, 1, 1, tzinfo=UTC)
    timestamps = tuple(start + timedelta(hours=i) for i in range(len(values)))
    return TimeSeries(
        timestamps=timestamps,
        values=tuple(float(value) for value in values),
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _build_engine_battery(runtime: Any) -> Battery | None:
    capacity_kwh = runtime.bat_cap * runtime.bat_factor
    max_power_kw = runtime.bat_lim_rate
    if capacity_kwh <= 0.0 or max_power_kw <= 0.0:
        return None
    soc_min = _normalise_fraction(runtime.soc_min)
    soc_max = _normalise_fraction(runtime.soc_max)
    soc_initial = _normalise_fraction(runtime.soc_last)
    return Battery(
        name=f"battery-{runtime.simulation_row_id}",
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_power_kw,
        max_discharge_kw=max_power_kw,
        soc_initial=soc_initial,
        soc_min=soc_min,
        soc_max=soc_max,
        charge_efficiency=runtime.bat_ch_eff,
        discharge_efficiency=runtime.bat_disch_eff,
    )


def _metadata_file_path(metadata: dict[str, Any], key: str) -> str | None:
    asset_files: dict[str, Any] = metadata.get("asset_files") or {}
    file_info = asset_files.get(key) or {}
    if not isinstance(file_info, dict):
        return None
    path = file_info.get("path") or file_info.get("filePath")
    return path if isinstance(path, str) and path else None


def _price_series_from_metadata(
    metadata: dict[str, Any],
    loader: CsvLoader,
    horizon: int,
) -> np.ndarray:
    price_path = _metadata_file_path(metadata, "day_ahead_price_csv")
    if price_path is None:
        return np.full(horizon, DEFAULT_IMPORT_PRICE_EUR_KWH)
    prices = loader(price_path)[:horizon]
    if len(prices) < horizon:
        padded = np.full(horizon, DEFAULT_IMPORT_PRICE_EUR_KWH)
        padded[: len(prices)] = prices
        prices = padded
    # TROEF day-ahead files are EUR/MWh; engine expects EUR/kWh.
    if float(np.nanmean(prices)) > 10.0:
        prices = prices / 1000.0
    return prices


def _solve_single_row_ai(
    environment_id: int,
    row_id: str,
    row: dict[str, Any],
    metadata: dict[str, Any],
    loader: CsvLoader,
    profiles: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict[str, Any]:
    """Run ezcross-engine AI dispatch for one environment simulation row."""
    runtime = map_metadata_to_runtime_input(
        environment_id=environment_id,
        simulation_row=row,
        metadata=metadata,
    )

    demand, pv_raw = profiles or (
        loader(runtime.demand_csv_path),
        loader(runtime.pv_csv_path),
    )
    pv = pv_raw * runtime.pv_factor
    horizon = len(demand)
    import_prices = _price_series_from_metadata(metadata, loader, horizon)
    export_prices = np.full(horizon, DEFAULT_EXPORT_PRICE_EUR_KWH)
    battery = _build_engine_battery(runtime)

    building = EngineBuilding(
        name=f"environment-{environment_id}-{row_id}",
        energy_profile=EnergyProfile(values=tuple(float(value) for value in demand)),
        battery=battery,
    )
    district = District(
        name=f"environment-{environment_id}",
        buildings=(building,),
        grid_limit_kw=max(0.001, runtime.sim_power_contract),
        horizon_hours=horizon,
    )
    forecasts = ForecastBundle(
        demand=_engine_series(
            kind="electric_demand",
            values=demand,
            unit="kW",
            year=runtime.sim_year,
        ),
        pv=_engine_series(
            kind="pv_generation",
            values=pv,
            unit="kW",
            year=runtime.sim_year,
        ),
        price=_engine_series(
            kind="price",
            values=import_prices,
            unit="EUR/kWh",
            year=runtime.sim_year,
        ),
        pricing_export=_engine_series(
            kind="export_price",
            values=export_prices,
            unit="EUR/kWh",
            year=runtime.sim_year,
        ),
    )
    scenario = Scenario(
        name=f"environment-{environment_id}-{row_id}-ai",
        district=district,
        forecasts=forecasts,
        horizon_hours=horizon,
        overrides={
            "power_use_factor": _normalise_fraction(runtime.sim_power_use),
            "soc_last": _normalise_fraction(runtime.soc_last),
        },
    )

    solution = run_optimization(
        scenario,
        algorithm="ai_dispatch",
        fallback_on_error=False,
    )

    def _values(name: str) -> np.ndarray:
        return np.asarray(solution.sequences[name].values, dtype=float)

    b_ch = _values("battery_charge_kw")
    b_dis = _values("battery_discharge_kw")
    soc = _values("soc_kwh")
    p_imp = _values("grid_import_kw")
    p_exp = _values("grid_export_kw")
    net = p_imp - p_exp
    capacity = runtime.bat_cap * runtime.bat_factor
    bess = min(1.0, solution.kpis.bess_cycles / 365.0) if capacity > 0.0 else 0.0

    def _r2(arr: np.ndarray) -> list[float]:
        return [round(float(v), 2) for v in arr]

    return {
        "kpis": {
            "sc": round(solution.kpis.self_consumption_pct / 100.0, 4),
            "ss": round(solution.kpis.self_sufficiency_pct / 100.0, 4),
            "bess": round(bess, 4),
            "fp": round(max(0.0, 1.0 - bess), 4),
            "cap": round(capacity, 2),
            "cost": round(solution.kpis.total_cost_eur, 2),
        },
        "series": {
            "demand": _r2(demand),
            "pv": _r2(pv),
            "grid_import": _r2(p_imp),
            "grid_export": _r2(p_exp),
            "battery_charge": _r2(b_ch),
            "battery_discharge": _r2(b_dis),
            "soc": _r2(soc),
            "net_load": _r2(net),
        },
        "hidden_fields": {
            **runtime.hidden_fields,
            "algorithm": "ai_dispatch",
            "solver": solution.metadata.solver,
        },
    }
