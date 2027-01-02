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

import copy
import io
import logging
import math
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
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ProfileKind, SimulationStatus
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.repositories import building as building_repo
from app.repositories import building_timeseries as timeseries_repo
from app.repositories import environment as environment_repo
from app.repositories import environment_run as run_repo
from app.repositories import user as user_repo
from app.repositories.run_handover import RunTakenError, take_run
from app.services.calculations.troef_building_kpis import KpiResult, compute_kpis
from app.services.calculations.troef_building_solver import SolverParams, solve_year
from app.services.environment_file_storage import read_environment_input_file
from app.services.run_errors import RunStoppedError
from app.services.troef.building_inputs import map_metadata_to_runtime_input
from app.services.troef.lec_runner import TROEF_LEC_ALGORITHM, execute_lec_run
from app.services.troef.schemas import TroefBuildingRuntimeInput
from app.services.troef.site_profiles import (
    DEMO_ACCOUNT_EMAIL,
    SiteProfile,
    load_site_profiles,
)

logger = logging.getLogger(__name__)

AI_DISPATCH_ALGORITHMS = {"ai_dispatch", "ai dispatch"}
DEFAULT_IMPORT_PRICE_EUR_KWH = 0.25
DEFAULT_EXPORT_PRICE_EUR_KWH = 0.08
_HOURS_PER_YEAR: int = 8760
_MAX_ERROR_MESSAGE_LEN: int = 2000


def _format_error_message(exc: Exception) -> str:
    """Format an exception message bounded to EnvironmentRun.error_message length."""
    text = str(exc).strip() or type(exc).__name__
    if len(text) <= _MAX_ERROR_MESSAGE_LEN:
        return text
    return f"{text[: _MAX_ERROR_MESSAGE_LEN - 3]}..."


def _coerce_int_id(raw: object) -> int | None:
    """Parse an integer entity ID, explicitly rejecting booleans and floats."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            return int(stripped)
        except ValueError:
            return None
    return None


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate and coerce *value* to a finite float within optional bounds."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, got bool")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number, got {value!r}") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {numeric!r}")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be > 0, got {numeric}")
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {numeric}")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {numeric}")
    return numeric


def _require_positive_int(value: Any, name: str) -> int:
    """Validate a strictly positive integer parameter (rejecting booleans)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value}")
    return value


def _validate_profile_array(
    raw: Any,
    name: str,
    *,
    expected_length: int | None = None,
) -> np.ndarray:
    """Validate a 1D non-empty finite float numpy profile and return a fresh copy."""
    try:
        arr = np.asarray(raw, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} profile could not be converted to floats") from exc
    if arr.ndim != 1:
        raise ValueError(f"{name} profile must be 1D, got shape {arr.shape}")
    if arr.size == 0:
        raise ValueError(f"{name} profile must not be empty")
    if expected_length is not None and arr.size != expected_length:
        raise ValueError(
            f"{name} profile must have {expected_length} hourly values, found {arr.size}"
        )
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"{name} profile contains non-finite values (NaN/Inf)")
    return arr.copy()


def _round_series_2(arr: np.ndarray, name: str) -> list[float]:
    """Validate finiteness and round a 1D series to 2 decimal places."""
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"{name} output series contains non-finite values")
    return [round(float(v), 2) for v in arr]


def _read_hourly_csv(content: bytes) -> np.ndarray:
    """Read a single-column hourly CSV into an 8760 float array.

    Expects the file to have one numeric column (kWh or kW per hour).
    Timestamped sub-hourly files are resampled to hourly means, then padded
    or clipped to 8760 points. Non-finite entries are replaced with 0.0.
    """
    import pandas as pd

    df = pd.read_csv(io.BytesIO(content), header=0)
    if df.empty or len(df.columns) == 0:
        return np.zeros(_HOURS_PER_YEAR, dtype=float)

    first_col = df.columns[0]
    value_cols = [col for col in df.columns[1:] if str(col).lower() != "currency"]
    value_col = value_cols[0] if value_cols else first_col
    series = pd.to_numeric(df[value_col], errors="coerce").fillna(0.0)

    if value_col != first_col and not pd.api.types.is_numeric_dtype(df[first_col]):
        timestamps = pd.to_datetime(df[first_col], errors="coerce")
        valid_timestamps = timestamps.notna()
        if valid_timestamps.mean() > 0.8 and timestamps[valid_timestamps].nunique() > 1:
            indexed = pd.Series(
                series[valid_timestamps].to_numpy(dtype=float),
                index=timestamps[valid_timestamps],
            )
            series = indexed.sort_index().resample("h").mean().fillna(0.0)

    arr: np.ndarray = np.asarray(series.values, dtype=float)
    arr = np.where(np.isfinite(arr), arr, 0.0)
    if len(arr) >= _HOURS_PER_YEAR:
        return arr[:_HOURS_PER_YEAR].copy()
    # Pad with zeros if shorter than a full year
    padded = np.zeros(_HOURS_PER_YEAR, dtype=float)
    padded[: len(arr)] = arr
    return padded


def _is_ai_dispatch_algorithm(algorithm: Any) -> bool:
    if not isinstance(algorithm, str):
        return False
    return algorithm.strip().lower() in AI_DISPATCH_ALGORITHMS


# ---------------------------------------------------------------------------
# Public entry-point
# ---------------------------------------------------------------------------


async def run_environment_run(
    run_id: int, db: AsyncSession, *, task_id: str | None = None
) -> None:
    """Execute a TROEF environment run end-to-end and persist results.

    Args:
        run_id: Primary key of the EnvironmentRun to execute.
        db: Async SQLAlchemy session.
        task_id: The task of the worker. One that the run was taken from stops with
            ``RunTakenError``.

    The run's status field transitions:  PENDING → RUNNING → COMPLETED / FAILED.
    Results are written to result_summary as a JSON-serialisable dict keyed by
    simulation row id.
    """
    run = await run_repo.get_environment_run(db, run_id)
    if run is None:
        raise ValueError(f"EnvironmentRun {run_id} not found")
    if task_id is not None:
        take_run(run, task_id)
    if run.status == SimulationStatus.RUNNING:
        raise RunStoppedError
    if run.status != SimulationStatus.PENDING:
        # It was handed out again after it ended.
        return

    await run_repo.update_environment_run_status(
        db, run, status=SimulationStatus.RUNNING
    )

    try:
        result_summary = await _execute_run(run, db)
        await run_repo.update_environment_run_results(
            db,
            run,
            result_summary=result_summary,
            status=SimulationStatus.COMPLETED,
        )
    except RunTakenError:
        raise
    except Exception as exc:
        error_message = _format_error_message(exc)
        logger.exception(
            "EnvironmentRun %d failed: %s",
            run_id,
            error_message,
            extra={"run_id": run_id, "algorithm": getattr(run, "algorithm", None)},
        )
        if isinstance(exc, SQLAlchemyError) and hasattr(db, "rollback"):
            try:
                await db.rollback()
            except SQLAlchemyError:
                logger.exception(
                    "Failed to roll back session after EnvironmentRun %d error",
                    run_id,
                    extra={"run_id": run_id},
                )
        try:
            await run_repo.update_environment_run_status(
                db,
                run,
                status=SimulationStatus.FAILED,
                error_message=error_message,
            )
        except SQLAlchemyError:
            logger.exception(
                "Failed to persist FAILED status for EnvironmentRun %d",
                run_id,
                extra={"run_id": run_id},
            )
        return

    logger.info(
        "EnvironmentRun %d completed successfully",
        run_id,
        extra={"run_id": run_id, "algorithm": getattr(run, "algorithm", None)},
    )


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
        or target_id <= 0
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
    row_target = _coerce_int_id(raw_id)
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
    lec_id = _coerce_int_id(metadata.get("lec_id"))
    if lec_id != target_id:
        raise ValueError(
            f"Run scope community {target_id} does not match lec_id"
            f" {metadata.get('lec_id')}"
        )
    for row_id in selected_ids:
        if row_id in rows:
            _check_row_scope(rows[row_id], kind, target_id, row_id, require=True)


def _validate_profile_pair(
    building_id: int,
    year: int,
    demand_ts: Any,
    pv_ts: Any,
) -> tuple[np.ndarray, np.ndarray]:
    """Validate stored demand and PV timeseries objects for a building/year."""
    arrays: list[np.ndarray] = []
    for label, series in (("demand", demand_ts), ("PV", pv_ts)):
        if series is None:
            raise ValueError(
                f"Building {building_id} has no {label} profile for {year};"
                " upload it before running"
            )
        values = _validate_profile_array(
            series.values,
            f"Building {building_id} {label} ({year})",
            expected_length=_HOURS_PER_YEAR,
        )
        arrays.append(values)
    return arrays[0], arrays[1]


async def _load_scoped_profiles(
    db: AsyncSession, building_id: int, year: int
) -> tuple[np.ndarray, np.ndarray]:
    """Stored hourly demand and PV of one building; never falls back to defaults."""
    demand_ts = await timeseries_repo.get_building_timeseries(
        db, building_id=building_id, kind=ProfileKind.DEMAND, year=year
    )
    pv_ts = await timeseries_repo.get_building_timeseries(
        db, building_id=building_id, kind=ProfileKind.PV, year=year
    )
    return _validate_profile_pair(building_id, year, demand_ts, pv_ts)


async def _load_site_profiles(
    db: AsyncSession, environment: Environment
) -> tuple[SiteProfile, SiteProfile]:
    owner = await user_repo.get_user_by_id(db, environment.user_id)
    return load_site_profiles(
        environment,
        is_demo_account=owner is not None and owner.email == DEMO_ACCOUNT_EMAIL,
    )


async def _execute_run(run: EnvironmentRun, db: AsyncSession) -> dict[str, Any]:
    """Run the solver for each selected simulation row and collect KPIs."""
    raw_metadata: Any = run.input_metadata_snapshot
    if raw_metadata is not None and not isinstance(raw_metadata, dict):
        raise ValueError("EnvironmentRun input_metadata_snapshot must be a mapping")
    metadata: dict[str, Any] = copy.deepcopy(raw_metadata) if raw_metadata else {}

    scope = _run_scope(metadata)

    raw_rows = metadata.get("simulation_rows")
    if raw_rows is not None and not isinstance(raw_rows, list):
        raise ValueError("metadata['simulation_rows'] must be a list")
    simulation_rows: list[dict[str, Any]] = [
        r for r in (raw_rows or []) if isinstance(r, dict)
    ]
    row_by_id: dict[str, dict[str, Any]] = {
        str(r.get("id", "")): r for r in simulation_rows
    }

    raw_selected: Any = run.selected_simulation_ids
    if raw_selected is None:
        selected_ids: list[str] = []
    elif isinstance(raw_selected, (str, bytes)) or not isinstance(
        raw_selected, (list, tuple)
    ):
        raise ValueError("selected_simulation_ids must be a list of simulation row ids")
    else:
        selected_ids = [str(item) for item in raw_selected]

    # Uploads take the same lock, so the files belong to what the tables say.
    environment = await environment_repo.lock_at_one_moment(db, run.environment_id)
    if environment is None:
        raise ValueError(f"Environment {run.environment_id} not found")
    await db.refresh(run)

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

    is_ai_dispatch = _is_ai_dispatch_algorithm(run.algorithm)
    price_values = _load_uploaded_prices(environment) if is_ai_dispatch else None
    profiles_by_row: dict[str, tuple[SiteProfile, SiteProfile]] = {}

    by_simulation_id: dict[str, Any] = {}
    profiles_by_year: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    resolved_years: dict[str, int] = {}

    if building_id is not None:
        distinct_years: list[int] = []
        seen_years: set[int] = set()
        for row_id in selected_ids:
            row = row_by_id.get(row_id)
            if row is None:
                continue
            row_copy = copy.deepcopy(row)
            _check_row_scope(row_copy, "building", building_id, row_id, require=False)
            year = map_metadata_to_runtime_input(
                environment_id=run.environment_id,
                simulation_row=row_copy,
                metadata=metadata,
            ).sim_year
            resolved_years[row_id] = year
            if year not in seen_years:
                seen_years.add(year)
                distinct_years.append(year)

        if len(distinct_years) == 1:
            year = distinct_years[0]
            profiles_by_year[year] = await _load_scoped_profiles(db, building_id, year)
        elif distinct_years:
            all_series = await timeseries_repo.list_building_timeseries(
                db, building_id=building_id
            )
            by_year_kind: dict[tuple[int, ProfileKind], Any] = {
                (ts.year, ts.kind): ts for ts in all_series
            }
            for year in distinct_years:
                profiles_by_year[year] = _validate_profile_pair(
                    building_id,
                    year,
                    by_year_kind.get((year, ProfileKind.DEMAND)),
                    by_year_kind.get((year, ProfileKind.PV)),
                )

        for row_id, year in resolved_years.items():
            demand_values, pv_values = profiles_by_year[year]
            profiles_by_row[row_id] = (
                SiteProfile(demand_values, "building"),
                SiteProfile(pv_values, "building"),
            )
    elif any(row_id in row_by_id for row_id in selected_ids):
        site_profiles = await _load_site_profiles(db, environment)
        profiles_by_row = dict.fromkeys(selected_ids, site_profiles)

    # Saving and uploading do not have to wait until the rows are solved.
    await db.commit()

    for row_id in selected_ids:
        row = row_by_id.get(row_id)
        if row is None:
            logger.warning(
                "Simulation row %r not found in metadata snapshot — skipping", row_id
            )
            continue

        row_copy = copy.deepcopy(row)
        demand, pv = profiles_by_row[row_id]

        # The solvers validate and copy the arrays, so rows can share them.
        profiles = (demand.values, pv.values)
        if is_ai_dispatch:
            row_result = _solve_single_row_ai(
                run.environment_id, row_id, row_copy, metadata, profiles, price_values
            )
        else:
            row_result = _solve_single_row(
                run.environment_id, row_id, row_copy, metadata, profiles
            )
        row_result["inputs"] = {"demand": demand.describe(), "pv": pv.describe()}
        by_simulation_id[row_id] = row_result

    if not by_simulation_id:
        raise ValueError("No selected simulation rows matched the metadata snapshot")

    # TROEF format: { [simId]: { kpis, series, hidden_fields, inputs } }
    # (frontend extractTroefSimResult expects this shape)
    return by_simulation_id


def _solve_single_row(
    environment_id: int,
    row_id: str,
    row: dict[str, Any],
    metadata: dict[str, Any],
    profiles: tuple[np.ndarray, np.ndarray],
) -> dict[str, Any]:
    """Map metadata to runtime params, solve the year, and return KPI dict."""
    runtime = map_metadata_to_runtime_input(
        environment_id=environment_id,
        simulation_row=row,
        metadata=metadata,
    )

    pv_factor = _require_finite_float(runtime.pv_factor, "pv_factor", min_value=0.0)
    bat_factor = _require_finite_float(runtime.bat_factor, "bat_factor", min_value=0.0)
    bat_cap = _require_finite_float(runtime.bat_cap, "bat_cap", min_value=0.0)
    bat_lim_rate = _require_finite_float(
        runtime.bat_lim_rate, "bat_lim_rate", min_value=0.0
    )
    sim_power_contract = _require_finite_float(
        runtime.sim_power_contract, "sim_power_contract", min_value=0.0
    )
    bat_ch_eff = _require_finite_float(
        runtime.bat_ch_eff, "bat_ch_eff", min_value=0.0, max_value=1.0
    )
    bat_disch_eff = _require_finite_float(
        runtime.bat_disch_eff, "bat_disch_eff", min_value=0.0, max_value=1.0
    )
    soc_max = _normalise_fraction(runtime.soc_max, name="soc_max")
    soc_min = _normalise_fraction(runtime.soc_min, name="soc_min")
    soc_last = _normalise_fraction(runtime.soc_last, name="soc_last")
    sim_power_use = _normalise_fraction(runtime.sim_power_use, name="sim_power_use")
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be <= soc_max ({soc_max})")
    soc_start = max(soc_min, min(soc_max, soc_last))

    bat_cap_kwh = bat_cap * bat_factor
    if bat_cap_kwh > 0.0 and bat_lim_rate > 0.0:
        if bat_ch_eff <= 0.0 or bat_disch_eff <= 0.0:
            raise ValueError(
                "Battery charge/discharge efficiencies must be > 0 when battery is active"
            )

    raw_demand, raw_pv = profiles
    demand = _validate_profile_array(
        raw_demand, "demand", expected_length=_HOURS_PER_YEAR
    )
    pv_raw = _validate_profile_array(raw_pv, "pv", expected_length=_HOURS_PER_YEAR)
    pv = pv_raw * pv_factor

    params = SolverParams(
        pv_factor=1.0,  # pv is already scaled
        bat_factor=bat_factor,
        bat_cycle=runtime.bat_cycle,
        soc_max=soc_max,
        soc_min=soc_min,
        soc_last=soc_start,
        sim_power_use=sim_power_use,
        sim_power_contract=sim_power_contract,
        bat_cap=bat_cap,
        bat_lim_rate=bat_lim_rate,
        bat_ch_eff=bat_ch_eff,
        bat_disch_eff=bat_disch_eff,
    )

    results = solve_year(demand, pv, params)
    if not results:
        raise ValueError(
            f"Solver returned no daily dispatch results for row {row_id!r}"
        )

    kpis = compute_kpis(demand, pv, results, bat_cap_kwh=bat_cap_kwh)
    if not isinstance(kpis, KpiResult):
        raise TypeError("Legacy compute_kpis call must return KpiResult")

    # Concatenate the 365 daily dispatch arrays into 8760-length year arrays
    b_ch = np.concatenate([r.B_ch_est for r in results])
    b_dis = np.concatenate([r.B_dis_est for r in results])
    soc = np.concatenate([r.SOC for r in results])
    p_imp = np.concatenate([r.P_imp for r in results])
    p_exp = np.concatenate([r.P_exp for r in results])
    net = p_imp - p_exp

    return {
        "kpis": {
            "sc": round(_require_finite_float(kpis.SC, "kpi.sc"), 4),
            "ss": round(_require_finite_float(kpis.SS, "kpi.ss"), 4),
            "bess": round(_require_finite_float(kpis.BESS, "kpi.bess"), 4),
            "fp": round(_require_finite_float(kpis.FP, "kpi.fp"), 4),
            "cap": round(_require_finite_float(kpis.Cap, "kpi.cap"), 2),
            "cost": round(_require_finite_float(kpis.Cost, "kpi.cost"), 2),
        },
        "series": {
            "demand": _round_series_2(demand, "demand"),
            "pv": _round_series_2(pv, "pv"),
            "grid_import": _round_series_2(p_imp, "grid_import"),
            "grid_export": _round_series_2(p_exp, "grid_export"),
            "battery_charge": _round_series_2(b_ch, "battery_charge"),
            "battery_discharge": _round_series_2(b_dis, "battery_discharge"),
            # A fraction: two decimals would be steps of 1% of the battery.
            "soc": [round(float(v), 4) for v in soc],
            "net_load": _round_series_2(net, "net_load"),
        },
        # Runs stored without it refilled the battery to a fixed level every midnight.
        "soc_start": round(soc_start, 4),
        "hidden_fields": {},
    }


def _normalise_fraction(value: float, *, name: str = "fraction") -> float:
    numeric = _require_finite_float(value, name, min_value=0.0, max_value=100.0)
    return numeric / 100.0 if numeric > 1.0 else numeric


def _engine_series(
    *,
    kind: str,
    values: np.ndarray,
    unit: str,
    year: int,
) -> TimeSeries:
    validated = _validate_profile_array(values, kind)
    start = datetime(year, 1, 1, tzinfo=UTC)
    timestamps = tuple(start + timedelta(hours=i) for i in range(len(validated)))
    return TimeSeries(
        timestamps=timestamps,
        values=tuple(float(value) for value in validated),
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


def _build_engine_battery(runtime: TroefBuildingRuntimeInput) -> Battery | None:
    bat_cap = _require_finite_float(runtime.bat_cap, "bat_cap", min_value=0.0)
    bat_factor = _require_finite_float(runtime.bat_factor, "bat_factor", min_value=0.0)
    max_power_kw = _require_finite_float(
        runtime.bat_lim_rate, "bat_lim_rate", min_value=0.0
    )
    capacity_kwh = bat_cap * bat_factor
    if capacity_kwh <= 0.0 or max_power_kw <= 0.0:
        return None
    soc_min = _normalise_fraction(runtime.soc_min, name="soc_min")
    soc_max = _normalise_fraction(runtime.soc_max, name="soc_max")
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be <= soc_max ({soc_max})")
    soc_initial = _normalise_fraction(runtime.soc_last, name="soc_last")
    charge_efficiency = _require_finite_float(
        runtime.bat_ch_eff, "bat_ch_eff", strictly_positive=True, max_value=1.0
    )
    discharge_efficiency = _require_finite_float(
        runtime.bat_disch_eff, "bat_disch_eff", strictly_positive=True, max_value=1.0
    )
    return Battery(
        name=f"battery-{runtime.simulation_row_id}",
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_power_kw,
        max_discharge_kw=max_power_kw,
        soc_initial=soc_initial,
        soc_min=soc_min,
        soc_max=soc_max,
        charge_efficiency=charge_efficiency,
        discharge_efficiency=discharge_efficiency,
    )


def _load_uploaded_prices(environment: Environment) -> np.ndarray | None:
    """Hourly prices of the environment's own price file, if it has one."""
    stored = read_environment_input_file(environment, "price")
    return _read_hourly_csv(stored.content) if stored is not None else None


def _import_price_series(price_values: np.ndarray | None, horizon: int) -> np.ndarray:
    validated_horizon = _require_positive_int(horizon, "horizon")
    if price_values is None:
        return np.full(validated_horizon, DEFAULT_IMPORT_PRICE_EUR_KWH, dtype=float)
    raw_loaded = np.asarray(price_values, dtype=float).reshape(-1)
    if raw_loaded.size == 0:
        return np.full(validated_horizon, DEFAULT_IMPORT_PRICE_EUR_KWH, dtype=float)
    if not bool(np.all(np.isfinite(raw_loaded))):
        raise ValueError("Day-ahead price series contains non-finite values (NaN/Inf)")
    prices = raw_loaded[:validated_horizon].copy()
    if len(prices) < validated_horizon:
        padded = np.full(validated_horizon, DEFAULT_IMPORT_PRICE_EUR_KWH, dtype=float)
        padded[: len(prices)] = prices
        prices = padded
    # TROEF day-ahead files are EUR/MWh; engine expects EUR/kWh.
    if float(np.mean(prices)) > 10.0:
        prices = prices / 1000.0
    return prices


def _solve_single_row_ai(
    environment_id: int,
    row_id: str,
    row: dict[str, Any],
    metadata: dict[str, Any],
    profiles: tuple[np.ndarray, np.ndarray],
    price_values: np.ndarray | None,
) -> dict[str, Any]:
    """Run ezcross-engine AI dispatch for one environment simulation row."""
    runtime = map_metadata_to_runtime_input(
        environment_id=environment_id,
        simulation_row=row,
        metadata=metadata,
    )

    pv_factor = _require_finite_float(runtime.pv_factor, "pv_factor", min_value=0.0)
    sim_power_contract = _require_finite_float(
        runtime.sim_power_contract, "sim_power_contract", min_value=0.0
    )
    bat_cap = _require_finite_float(runtime.bat_cap, "bat_cap", min_value=0.0)
    bat_factor = _require_finite_float(runtime.bat_factor, "bat_factor", min_value=0.0)

    raw_demand, raw_pv = profiles
    demand = _validate_profile_array(raw_demand, "demand")
    horizon = len(demand)
    pv_raw = _validate_profile_array(raw_pv, "pv", expected_length=horizon)
    pv = pv_raw * pv_factor

    import_prices = _import_price_series(price_values, horizon)
    export_prices = np.full(horizon, DEFAULT_EXPORT_PRICE_EUR_KWH, dtype=float)
    battery = _build_engine_battery(runtime)

    building = EngineBuilding(
        name=f"environment-{environment_id}-{row_id}",
        energy_profile=EnergyProfile(values=tuple(float(value) for value in demand)),
        battery=battery,
    )
    district = District(
        name=f"environment-{environment_id}",
        buildings=(building,),
        grid_limit_kw=max(0.001, sim_power_contract),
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
            "power_use_factor": _normalise_fraction(
                runtime.sim_power_use, name="sim_power_use"
            ),
            "soc_last": _normalise_fraction(runtime.soc_last, name="soc_last"),
        },
    )

    solution = run_optimization(
        scenario,
        algorithm="ai_dispatch",
        fallback_on_error=False,
    )

    def _values(name: str) -> np.ndarray:
        if name not in solution.sequences:
            raise ValueError(f"AI dispatch solution missing required sequence {name!r}")
        return _validate_profile_array(solution.sequences[name].values, name)

    b_ch = _values("battery_charge_kw")
    b_dis = _values("battery_discharge_kw")
    soc = _values("soc_kwh")
    p_imp = _values("grid_import_kw")
    p_exp = _values("grid_export_kw")
    net = p_imp - p_exp
    capacity = bat_cap * bat_factor
    bess_cycles = _require_finite_float(
        solution.kpis.bess_cycles, "kpi.bess_cycles", min_value=0.0
    )
    bess = min(1.0, bess_cycles / 365.0) if capacity > 0.0 else 0.0
    self_consumption_pct = _require_finite_float(
        solution.kpis.self_consumption_pct, "kpi.self_consumption_pct"
    )
    self_sufficiency_pct = _require_finite_float(
        solution.kpis.self_sufficiency_pct, "kpi.self_sufficiency_pct"
    )
    total_cost_eur = _require_finite_float(
        solution.kpis.total_cost_eur, "kpi.total_cost_eur"
    )

    return {
        "kpis": {
            "sc": round(self_consumption_pct / 100.0, 4),
            "ss": round(self_sufficiency_pct / 100.0, 4),
            "bess": round(bess, 4),
            "fp": round(max(0.0, 1.0 - bess), 4),
            "cap": round(capacity, 2),
            "cost": round(total_cost_eur, 2),
        },
        "series": {
            "demand": _round_series_2(demand, "demand"),
            "pv": _round_series_2(pv, "pv"),
            "grid_import": _round_series_2(p_imp, "grid_import"),
            "grid_export": _round_series_2(p_exp, "grid_export"),
            "battery_charge": _round_series_2(b_ch, "battery_charge"),
            "battery_discharge": _round_series_2(b_dis, "battery_discharge"),
            "soc": _round_series_2(soc, "soc"),
            "net_load": _round_series_2(net, "net_load"),
        },
        "hidden_fields": {
            **copy.deepcopy(runtime.hidden_fields),
            "algorithm": "ai_dispatch",
            "solver": solution.metadata.solver,
        },
    }
