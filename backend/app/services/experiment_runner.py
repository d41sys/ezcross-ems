"""Experiment orchestration service.

Loads an Experiment from the DB, assembles a District from its linked
Environment/Buildings/Assets, runs each requested algorithm via
ezcross-engine, collects KPIs, and persists results.

Import path:  app.services.experiment_runner
"""

from __future__ import annotations

import csv
import importlib.util
import json
import logging
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.enums import AssetType, ExperimentStatus, ProfileKind
from app.models.experiment import Experiment
from app.repositories.asset import get_assets_by_building
from app.repositories.building import (
    get_buildings,
    get_buildings_by_ids,
    get_buildings_by_lec_id,
)
from app.repositories.building_timeseries import list_building_timeseries
from app.repositories.dataset_repository import get_by_id as get_dataset_by_id
from app.repositories.environment import get_environment
from app.repositories.experiment_repository import (
    get_experiment,
    update_experiment_progress,
    update_experiment_results,
    update_experiment_status,
)
from app.repositories.lec import get_lec
from app.services.alert_rule_service import AlertRuleService
from app.services.config_service import ConfigService
from app.services.library_service import UPLOAD_DIR

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional engine import — guard so the module loads without the package
# ---------------------------------------------------------------------------

try:
    from ezcross_engine import Building as EngineBuilding
    from ezcross_engine import District, Scenario, run_optimization
    from ezcross_engine.data import (  # type: ignore[attr-defined]
        EnergyProfile,
        ForecastBundle,
        TimeSeries,
    )
    from ezcross_engine.devices import Battery, SolarPV
    from ezcross_engine.forecasting import run_forecasting_workflow

    EZCROSS_AVAILABLE = True
except ImportError:
    EZCROSS_AVAILABLE = False

# Probe only: importing MetaLearn pulls in torch, whose bundled libomp aborts any process that later
# loads LightGBM's libomp (macOS). The aggregator is imported where a metalearn run needs it.
METALEARN_AVAILABLE = importlib.util.find_spec("metalearn") is not None

# ---------------------------------------------------------------------------
# KPI mapping: experiment kpi_id  →  KPIs attribute name (None = unavailable)
# ---------------------------------------------------------------------------

KPI_MAP: dict[str, str | None] = {
    "cost_saving": "total_cost_eur",
    "peak_reduction": "peak_reduction_pct",
    "self_suff": "self_sufficiency_pct",
    "self_consumption": "self_consumption_pct",
    "co2_reduction": "co2_reduction_kg",
    "co2": "co2_kg",
    "grid_import": "grid_import_kwh",
    "grid_export": "grid_export_kwh",
    "pv_generation": "pv_generation_kwh",
    "pv_curtailed": "pv_curtailed_kwh",
    "bess_cycles": "bess_cycles",
    "bess_utilisation": "bess_utilisation_pct",
    "peak_import": "peak_import_kw",
    "aggregator_margin": "aggregator_margin_eur",
    "coordination_savings": "coordination_savings_eur",
    "bill_baseline": "bill_baseline_eur",
    "prosumer_bill": "prosumer_bill_eur",
    "rmse": None,  # forecasting KPI — not produced by optimisation algorithms
    "smape": None,  # forecasting KPI — not produced by optimisation algorithms
}

# Placeholder length for a full calendar year at hourly resolution
_HORIZON_HOURS = 8760


def _make_timestamp() -> str:
    """Return a [HH:MM:SS] prefix string for log entries."""
    return datetime.now(UTC).strftime("[%H:%M:%S]")


def _build_placeholder_profile() -> EnergyProfile:
    """Return an all-zero EnergyProfile for 8 760 hours."""
    return EnergyProfile(values=tuple([0.0] * _HORIZON_HOURS))


def _normalise_profile_values(
    values: list[float] | tuple[float, ...],
) -> tuple[float, ...]:
    """Return an immutable 8 760-point hourly profile, padded or clipped."""
    cleaned = tuple(float(value) for value in values)
    if len(cleaned) >= _HORIZON_HOURS:
        return cleaned[:_HORIZON_HOURS]
    return (*cleaned, *(0.0 for _ in range(_HORIZON_HOURS - len(cleaned))))


def _build_energy_profile(values: tuple[float, ...]) -> EnergyProfile:
    """Return an immutable engine profile with hourly kW values."""
    return EnergyProfile(values=values, unit="kW", cadence_minutes=60)


def _build_forecast(
    *,
    demand_values: tuple[float, ...],
    pv_values: tuple[float, ...],
    year: int,
    price_values: tuple[float, ...] | None = None,
    cadence_minutes: int = 60,
) -> ForecastBundle:
    """Return a ForecastBundle for uploaded or placeholder profiles."""
    horizon = len(demand_values)
    start = datetime(year, 1, 1, tzinfo=UTC)
    timestamps = tuple(
        start + timedelta(minutes=i * cadence_minutes) for i in range(horizon)
    )
    demand_ts = TimeSeries(
        timestamps=timestamps,
        values=demand_values,
        unit="kW",
        cadence_minutes=cadence_minutes,
        kind="electric_demand",
    )
    pv_ts = TimeSeries(
        timestamps=timestamps,
        values=pv_values,
        unit="kW",
        cadence_minutes=cadence_minutes,
        kind="pv_generation",
    )
    price_ts = (
        TimeSeries(
            timestamps=timestamps,
            values=price_values,
            unit="EUR/kWh",
            cadence_minutes=cadence_minutes,
            kind="price",
        )
        if price_values is not None
        else None
    )
    return ForecastBundle(demand=demand_ts, pv=pv_ts, price=price_ts)


def _resolve_day_ahead_price_profile(
    environment: Any,
) -> tuple[tuple[float, ...], int] | None:
    """Read wholesale day-ahead price CSV from environment asset files.

    Returns (price_values, cadence_minutes) or None if not configured.
    """
    meta = (
        getattr(environment, "metadata_", None)
        or getattr(environment, "metadata", None)
        or {}
    )
    asset_files = meta.get("asset_files") or {}
    price_info = asset_files.get("day_ahead_price_csv")
    if not price_info or not isinstance(price_info, dict):
        return None

    raw_path = price_info.get("path") or price_info.get("filePath")
    if not raw_path:
        return None

    p = Path(raw_path)
    if not p.is_absolute():
        p = Path(UPLOAD_DIR) / raw_path
    if not p.exists():
        for candidate in (
            Path(raw_path),
            Path("backend") / raw_path,
            Path("..") / raw_path,
        ):
            if candidate.exists():
                p = candidate
                break

    if not p.exists():
        return None

    try:
        import numpy as np
        import pandas as pd

        df = pd.read_csv(p)
        price_col = None
        for col in (
            "price",
            "day_ahead_price",
            "wholesale_price",
            "electricity_pricing",
            "value",
        ):
            if col in df.columns:
                price_col = col
                break
        if price_col is None:
            for col in df.columns:
                if np.issubdtype(df[col].dtype, np.number):
                    price_col = col
                    break

        if price_col is None:
            return None

        vals = tuple(float(v) for v in df[price_col].dropna().values)
        cadence_minutes = 15 if len(vals) >= 96 and len(vals) % 96 == 0 else 60
        return vals, cadence_minutes
    except Exception as exc:
        logger.warning("Failed to parse day_ahead_price_csv at %s: %s", p, exc)
        return None


async def _latest_profile(
    db: AsyncSession,
    *,
    building_id: int,
    kind: ProfileKind,
) -> tuple[int, tuple[float, ...]] | None:
    """Return the newest uploaded profile for a building/kind, if present."""
    profiles = await list_building_timeseries(db, building_id=building_id)
    matching = [profile for profile in profiles if profile.kind == kind]
    if not matching:
        return None
    selected = max(
        matching,
        key=lambda profile: (
            profile.year,
            profile.uploaded_at.isoformat() if profile.uploaded_at else "",
        ),
    )
    return selected.year, _normalise_profile_values(selected.values)


def _sum_profiles(profiles: list[tuple[float, ...]]) -> tuple[float, ...]:
    """Hour-wise sum of aligned hourly profiles."""
    if not profiles:
        return tuple(0.0 for _ in range(_HORIZON_HOURS))
    return tuple(
        sum(profile[hour] for profile in profiles) for hour in range(_HORIZON_HOURS)
    )


def _asset_capacity_kw(asset: Any, default: float) -> float:
    value = float(asset.capacity_kw or 0.0)
    return value if value > 0.0 else default


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_fraction(value: Any, default: float) -> float:
    numeric = _as_float(value, default)
    return numeric / 100.0 if numeric > 1.0 else numeric


def _first_simulation_row(metadata: dict[str, Any] | None) -> dict[str, Any]:
    rows = (metadata or {}).get("simulation_rows") or []
    if not isinstance(rows, list):
        return {}
    first = next((row for row in rows if isinstance(row, dict)), {})
    return first if isinstance(first, dict) else {}


def _param(
    params: dict[str, Any],
    key: str,
    default: Any = None,
) -> Any:
    value = params.get(key)
    return default if value is None else value


def _build_battery(
    asset: Any,
    *,
    params: dict[str, Any] | None = None,
    simulation_row: dict[str, Any] | None = None,
) -> Battery | None:
    """Convert a backend BATTERY asset into an engine Battery."""
    params = params or {}
    simulation_row = simulation_row or {}

    configured_storage = _param(params, "assets.storage_kwh", asset.storage_kwh)
    capacity_kwh = _as_float(configured_storage, 0.0)
    if simulation_row:
        battery_scale = _as_float(simulation_row.get("batteryScale"), capacity_kwh)
        battery_factor = _as_float(simulation_row.get("batteryCapacity"), 1.0)
        capacity_kwh = battery_scale * battery_factor
    if capacity_kwh <= 0.0:
        capacity_kwh = max(float(asset.capacity_kw or 0.0) * 2.0, 1.0)

    configured_power = _param(params, "assets.battery_rate", asset.capacity_kw)
    power_kw = _as_float(configured_power, max(capacity_kwh / 2.0, 1.0))
    if simulation_row:
        power_kw = _as_float(simulation_row.get("batteryRate"), power_kw)
    if power_kw <= 0.0:
        power_kw = _asset_capacity_kw(asset, max(capacity_kwh / 2.0, 1.0))

    charge_efficiency = _as_fraction(
        simulation_row.get(
            "chargeEff",
            _param(params, "assets.charge_efficiency", asset.efficiency),
        ),
        0.95,
    )
    discharge_efficiency = _as_fraction(
        simulation_row.get(
            "dischargeEff",
            _param(params, "assets.discharge_efficiency", asset.efficiency),
        ),
        0.95,
    )
    return Battery(
        name=asset.name,
        capacity_kwh=capacity_kwh,
        max_charge_kw=power_kw,
        max_discharge_kw=power_kw,
        charge_efficiency=max(0.01, min(1.0, charge_efficiency)),
        discharge_efficiency=max(0.01, min(1.0, discharge_efficiency)),
        soc_min=_as_fraction(
            simulation_row.get("socMin", _param(params, "assets.soc_min", 10.0)),
            0.10,
        ),
        soc_max=_as_fraction(
            simulation_row.get("socMax", _param(params, "assets.soc_max", 90.0)),
            0.90,
        ),
        soc_initial=_as_fraction(
            simulation_row.get("socLast", _param(params, "assets.initial_soc", 50.0)),
            0.50,
        ),
    )


def _build_solar_pv(asset: Any) -> SolarPV | None:
    capacity_kw = float(asset.capacity_kw or 0.0)
    if capacity_kw <= 0.0:
        return None
    return SolarPV(name=asset.name, nominal_kw=capacity_kw)


def _extract_kpis(solution: Any, kpi_ids: list[str]) -> dict[str, float | None]:
    """Map experiment kpi_ids to values from solution.kpis.

    Returns a dict of {kpi_id: value_or_None}.
    """
    kpis_obj = solution.kpis
    result: dict[str, float | None] = {}
    for kpi_id in kpi_ids:
        attr = KPI_MAP.get(kpi_id)
        if attr is None:
            result[kpi_id] = None
        else:
            raw = getattr(kpis_obj, attr, None)
            result[kpi_id] = float(raw) if raw is not None else None
    return result


def _solution_chart_data(
    solution: Any,
    *,
    max_points: int = _HORIZON_HOURS,
) -> list[dict[str, float | int | str]]:
    """Convert an engine Solution into result-page dispatch time-series rows."""
    sequences = solution.sequences
    horizon = min(int(sequences.sizes.get("time", 0)), max_points)
    if horizon <= 0:
        return []

    def values(name: str) -> list[float]:
        if name not in sequences:
            return [0.0] * horizon
        raw = sequences[name].values
        return [round(float(raw[i]), 4) for i in range(horizon)]

    demand = values("demand_kw")
    pv = values("pv_kw")
    grid_import = values("grid_import_kw")
    grid_export = values("grid_export_kw")
    charge = values("battery_charge_kw")
    discharge = values("battery_discharge_kw")
    soc = values("soc_kwh")
    sub_imp = values("substation_import_kw")
    sub_exp = values("substation_export_kw")
    tariff_imp = values("retail_tariff_imp")
    tariff_exp = values("retail_tariff_exp")

    return [
        {
            "hour": hour,
            "t": f"{hour % 24:02d}:00",
            "demand": demand[hour],
            "pv": pv[hour],
            "gridImport": grid_import[hour],
            "gridExport": grid_export[hour],
            "batteryCharge": charge[hour],
            "batteryDischarge": discharge[hour],
            "soc": soc[hour],
            "netLoad": round(grid_import[hour] - grid_export[hour], 4),
            "substationImport": sub_imp[hour],
            "substationExport": sub_exp[hour],
            "retailTariffImp": tariff_imp[hour],
            "retailTariffExp": tariff_exp[hour],
        }
        for hour in range(horizon)
    ]


def _serialize_multi_level_data(
    solution: Any,
    district: Any,
    forecast: Any,
) -> tuple[
    list[dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    list[dict[str, Any]],
]:
    """Serialize aggregator and per-building dispatch data and 25-col dataframe rows."""
    import numpy as np

    sequences = getattr(solution, "sequences", None)
    if sequences is None or "substation_import_kw" not in sequences:
        return [], {}, []

    horizon = int(sequences.sizes.get("time", 0))
    time_coords = sequences.coords.get("time")
    cadence = 60
    if time_coords is not None and len(time_coords) > 1:
        try:
            diff = time_coords.values[1] - time_coords.values[0]
            cadence = max(1, int(diff / np.timedelta64(1, "m")))
        except Exception:
            cadence = 60

    def fmt_time(t_idx: int) -> str:
        if cadence == 15:
            total_mins = t_idx * 15
            return f"{(total_mins // 60) % 24:02d}:{total_mins % 60:02d}"
        return f"{t_idx % 24:02d}:00"

    sub_imp = sequences["substation_import_kw"].values
    sub_exp = sequences["substation_export_kw"].values
    sub_net = (
        sequences["substation_net_kw"].values
        if "substation_net_kw" in sequences
        else (sub_imp - sub_exp)
    )
    pi_da = (
        sequences["day_ahead_price"].values
        if "day_ahead_price" in sequences
        else np.zeros(horizon)
    )
    retail_imp = (
        sequences["retail_tariff_imp"].values
        if "retail_tariff_imp" in sequences
        else np.zeros(horizon)
    )
    retail_exp = (
        sequences["retail_tariff_exp"].values
        if "retail_tariff_exp" in sequences
        else np.zeros(horizon)
    )

    aggregator_chart_data: list[dict[str, Any]] = [
        {
            "timeStep": t,
            "t": fmt_time(t),
            "substationImport": round(float(sub_imp[t]), 4),
            "substationExport": round(float(sub_exp[t]), 4),
            "netLoad": round(float(sub_net[t]), 4),
            "wholesalePrice": round(float(pi_da[t]), 4),
            "retailTariffImp": round(float(retail_imp[t]), 4),
            "retailTariffExp": round(float(retail_exp[t]), 4),
        }
        for t in range(horizon)
    ]

    building_names = (
        list(sequences.coords["building"].values)
        if "building" in sequences.coords
        else []
    )
    building_chart_data: dict[str, list[dict[str, Any]]] = {}

    for b_name in building_names:
        b_dem = (
            sequences["building_demand_kw"].sel(building=b_name).values
            if "building_demand_kw" in sequences
            else np.zeros(horizon)
        )
        b_pv = (
            sequences["building_pv_kw"].sel(building=b_name).values
            if "building_pv_kw" in sequences
            else np.zeros(horizon)
        )
        b_imp = (
            sequences["building_grid_import_kw"].sel(building=b_name).values
            if "building_grid_import_kw" in sequences
            else np.zeros(horizon)
        )
        b_exp = (
            sequences["building_grid_export_kw"].sel(building=b_name).values
            if "building_grid_export_kw" in sequences
            else np.zeros(horizon)
        )
        b_ch = (
            sequences["building_battery_charge_kw"].sel(building=b_name).values
            if "building_battery_charge_kw" in sequences
            else np.zeros(horizon)
        )
        b_dis = (
            sequences["building_battery_discharge_kw"].sel(building=b_name).values
            if "building_battery_discharge_kw" in sequences
            else np.zeros(horizon)
        )
        b_soc = (
            sequences["building_soc"].sel(building=b_name).values
            if "building_soc" in sequences
            else np.zeros(horizon)
        )
        b_soe = (
            sequences["building_soc_kwh"].sel(building=b_name).values
            if "building_soc_kwh" in sequences
            else np.zeros(horizon)
        )

        building_chart_data[b_name] = [
            {
                "timeStep": t,
                "t": fmt_time(t),
                "demand": round(float(b_dem[t]), 4),
                "pv": round(float(b_pv[t]), 4),
                "batteryCharge": round(float(b_ch[t]), 4),
                "batteryDischarge": round(float(b_dis[t]), 4),
                "soc": round(float(b_soc[t]), 4),
                "soe": round(float(b_soe[t]), 4),
                "gridImport": round(float(b_imp[t]), 4),
                "gridExport": round(float(b_exp[t]), 4),
                "netLoad": round(float(b_imp[t] - b_exp[t]), 4),
            }
            for t in range(horizon)
        ]

    dataframe_rows: list[dict[str, Any]] = []
    try:
        from ezcross_engine.algorithms.day_ahead_aggregator import (
            generate_dataframe_parity_rows,
        )

        dataframe_rows = generate_dataframe_parity_rows(solution, district, forecast)
    except Exception as exc:
        logger.warning("Failed to generate dataframe parity rows: %s", exc)

    return aggregator_chart_data, building_chart_data, dataframe_rows


def _sanitize_for_json(obj: Any) -> Any:
    """Recursively replace NaN, inf, -inf and numpy objects with valid JSON equivalents."""
    import math

    import numpy as np

    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, (np.floating, np.integer)):
        val = float(obj) if isinstance(obj, np.floating) else int(obj)
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return None
        return val
    if isinstance(obj, np.ndarray):
        return [_sanitize_for_json(v) for v in obj.tolist()]
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_json(v) for v in obj]
    return obj


def _run_dataset_forecast(
    exp: Any,
    dataset_path: str | Path,
    *,
    time_series_inputs: list[dict[str, Any]] | None = None,
    env_latitude: float | None = None,
    env_longitude: float | None = None,
    log_callback: Any = None,
) -> dict[str, Any]:
    """Run the notebook-shaped forecasting workflow for an experiment."""
    quantile_levels = getattr(exp, "quantile_levels", None) or [0.1, 0.5, 0.9]
    backtest_config = getattr(exp, "backtest_config", None)

    # Build the base list of time-series inputs.
    base_inputs: list[dict[str, Any]] = (
        time_series_inputs
        if time_series_inputs is not None
        else list(getattr(exp, "time_series_inputs", []) or [])
    )

    # Inject Open-Meteo weather covariates when requested.
    weather_source = getattr(exp, "weather_source", None)
    lat = getattr(exp, "latitude", None) or env_latitude
    lon = getattr(exp, "longitude", None) or env_longitude
    if weather_source == "open_meteo" and lat is not None and lon is not None:
        weather_inputs = _weather_time_series_inputs(
            dataset_path=Path(dataset_path),
            latitude=float(lat),
            longitude=float(lon),
            roles=["temperature", "irradiance"],
        )
        base_inputs = base_inputs + weather_inputs
        logger.info(
            "Experiment %s: injected %d Open-Meteo weather role(s).",
            getattr(exp, "id", "?"),
            len(weather_inputs),
        )

    # Forecast-playground config (forecast tasks). Absent for classic
    # experiments, which keep the workflow defaults.
    raw_run_config = getattr(exp, "forecast_run_config", None)
    run_config: dict[str, Any] = (
        raw_run_config if isinstance(raw_run_config, dict) else {}
    )

    return run_forecasting_workflow(
        csv_path=dataset_path,
        target_column=str(exp.target_column or ""),
        covariate_columns=list(exp.covariate_columns or []),
        validation_days=int(exp.forecast_horizon_days or 1),
        validation_window_days=getattr(exp, "validation_window_days", None),
        forecast_horizon_steps=getattr(exp, "forecast_horizon_steps", None),
        algorithm_ids=list(exp.algorithm_ids or []),
        kpi_ids=list(exp.kpi_ids or []),
        time_series_inputs=base_inputs,
        target_role=str(getattr(exp, "target_role", None) or "load"),
        model_selection=dict(getattr(exp, "model_selection", {}) or {}),
        quantile_levels=quantile_levels,
        backtest=backtest_config,
        model_params=run_config.get("model_params"),
        lookback_days=run_config.get("lookback_days"),
        forecast_horizon_hours=run_config.get("horizon_hours"),
        auto_candidates=run_config.get("auto_candidates"),
        primary_metric=run_config.get("primary_metric"),
        time_column=run_config.get("time_column"),
        data_end=run_config.get("data_end"),
        latitude=run_config.get("latitude"),
        longitude=run_config.get("longitude"),
        timezone=run_config.get("timezone"),
        data_timezone=run_config.get("data_timezone"),
        issued_covariates=run_config.get("issued_covariates"),
        log_callback=log_callback,
    )


async def _resolve_forecast_time_series_inputs(
    db: AsyncSession,
    exp: Any,
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    for item in list(getattr(exp, "time_series_inputs", []) or []):
        if "csv_path" in item:
            resolved.append(dict(item))
            continue
        dataset_id = item.get("dataset_id")
        if dataset_id is None:
            raise ValueError("Forecast time-series input is missing dataset_id")
        dataset = await get_dataset_by_id(db, int(dataset_id))
        if dataset is None:
            raise ValueError(f"Dataset {dataset_id} not found (experiment {exp.id})")
        if dataset.uploaded_by != exp.created_by:
            raise ValueError(f"Dataset {dataset_id} is not owned by experiment creator")
        resolved.append(
            {
                **dict(item),
                "csv_path": str(UPLOAD_DIR / dataset.file_path),
            }
        )
    return resolved


_ROBUST_QUANTILE_KEY = {"p10": "p10", "p50": "p50", "p90": "p90"}


async def _coupled_demand_values(
    db: AsyncSession,
    exp: Any,
) -> tuple[float, ...] | None:
    """Build a demand profile from a referenced forecasting experiment.

    Returns an 8 760-point profile from the source experiment's forecast rows
    (using ``robust_quantile`` when set, else the point forecast), or None when
    no coupling is configured or the source has no usable results.
    """
    source_id = getattr(exp, "forecast_source_experiment_id", None)
    if source_id is None:
        return None
    source = await get_experiment(db, int(source_id))
    if source is None or source.created_by != exp.created_by:
        raise ValueError("Forecast source experiment not found")
    results = source.results or {}
    rows = results.get("forecastRows") or []
    if not isinstance(rows, list) or not rows:
        return None

    quantile = getattr(exp, "robust_quantile", None)
    key = _ROBUST_QUANTILE_KEY.get(quantile or "", None)
    values: list[float] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = row.get(key) if key is not None else None
        if raw is None:
            raw = row.get("forecasted", row.get("forecast"))
        values.append(_as_float(raw, 0.0))
    if not values:
        return None
    return _normalise_profile_values(values)


async def _load_scoped_buildings(
    db: AsyncSession,
    exp: Experiment,
) -> list[Building]:
    """Load buildings for *exp* strictly scoped to ``exp.environment_id``."""
    if exp.environment_id is None:
        raise ValueError(f"Experiment {exp.id} has no environment_id set")

    if exp.optimization_scope == "building" and exp.building_ids:
        unique_ids = list(dict.fromkeys(exp.building_ids))
        db_buildings = await get_buildings_by_ids(
            db, unique_ids, environment_id=exp.environment_id
        )
        if len(db_buildings) != len(unique_ids):
            raise ValueError(
                f"One or more target buildings do not belong to environment "
                f"{exp.environment_id} (experiment {exp.id})"
            )
        logger.info(
            "Experiment %d: targeting specific buildings %s",
            exp.id,
            unique_ids,
        )
        return db_buildings

    if exp.optimization_scope == "lec" and exp.lec_id:
        lec = await get_lec(db, exp.lec_id, environment_id=exp.environment_id)
        if lec is None:
            raise ValueError(
                f"LEC {exp.lec_id} not found in environment "
                f"{exp.environment_id} (experiment {exp.id})"
            )
        db_buildings = await get_buildings_by_lec_id(
            db, exp.lec_id, environment_id=exp.environment_id
        )
        logger.info("Experiment %d: targeting LEC %s buildings", exp.id, exp.lec_id)
        return db_buildings

    db_buildings = await get_buildings(
        db, exp.environment_id, ids=exp.building_ids or None
    )
    if exp.building_ids:
        unique_ids = list(dict.fromkeys(exp.building_ids))
        if len(db_buildings) != len(unique_ids):
            raise ValueError(
                f"One or more target buildings do not belong to environment "
                f"{exp.environment_id} (experiment {exp.id})"
            )
    logger.info(
        "Experiment %d: targeting buildings from environment %s",
        exp.id,
        exp.environment_id,
    )
    return db_buildings


def _weather_time_series_inputs(
    *,
    dataset_path: Path,
    latitude: float,
    longitude: float,
    roles: list[str],
    forecast_days: int = 7,
) -> list[dict[str, Any]]:
    """Try to fetch Open-Meteo weather covariates and write to a temp CSV.

    Returns a list of time_series_inputs entries for the weather roles, or an
    empty list when fetch fails (non-blocking).
    """
    try:
        import pandas as pd  # type: ignore[import-untyped]

        from app.services.weather.open_meteo import fetch_weather_covariates

        # Read just the first/last timestamps from the dataset CSV to scope the
        # archive fetch to the dataset's actual span.
        raw = pd.read_csv(dataset_path, nrows=50_000)  # noqa: PD901
        _time_hints = ("date", "time", "timestamp")
        time_col = next(
            (c for c in raw.columns if any(h in c.lower() for h in _time_hints)),
            None,
        )
        if time_col is None:
            return []
        timestamps = pd.to_datetime(raw[time_col], errors="coerce").dropna()
        if timestamps.empty:
            return []
        start_dt = timestamps.iloc[0].date()
        end_dt = timestamps.iloc[-1].date()

        past_series = fetch_weather_covariates(
            latitude=latitude,
            longitude=longitude,
            start=start_dt,
            end=end_dt,
            roles=roles,
            future=False,
        )
        future_series = fetch_weather_covariates(
            latitude=latitude,
            longitude=longitude,
            start=start_dt,
            end=end_dt,
            roles=roles,
            future=True,
            forecast_days=forecast_days,
        )

        inputs: list[dict[str, Any]] = []
        for role in roles:
            ps = past_series.get(role)
            fs = future_series.get(role)
            if ps is None:
                continue
            # Merge past + future, deduplicate by timestamp, write to temp CSV.
            all_rows: dict[str, float] = {}
            for ts, val in zip(ps.timestamps, ps.values, strict=False):
                all_rows[ts] = val
            if fs is not None:
                for ts, val in zip(fs.timestamps, fs.values, strict=False):
                    all_rows.setdefault(ts, val)

            tmp = tempfile.NamedTemporaryFile(
                mode="w", suffix=".csv", delete=False, newline=""
            )
            writer = csv.writer(tmp)
            writer.writerow(["timestamp", role])
            for ts, val in sorted(all_rows.items()):
                writer.writerow([ts, val])
            tmp.close()

            inputs.append(
                {
                    "role": role,
                    "csv_path": tmp.name,
                    "time_column": "timestamp",
                    "value_column": role,
                }
            )
        return inputs
    except Exception as exc:  # noqa: BLE001 — non-blocking; weather is optional
        logger.info(
            "Open-Meteo weather fetch skipped (non-fatal): %s",
            exc,
        )
        return []


def _horizon_step_log(horizon_steps: int | None) -> str:
    if horizon_steps is None:
        return ""
    return f", {horizon_steps} horizon step(s)"


def _dispatch_auto_explanation(
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    service: str,
    target: str,
) -> None:
    """Enqueue Celery task to generate explanation artifacts."""
    try:
        from app.tasks.explanation_artifact_task import generate_explanation_task

        generate_explanation_task.delay(
            experiment_id,
            workspace_id,
            owner_id,
            service,
            target,
        )
    except Exception as xai_exc:
        logger.warning(
            "Experiment %d: Failed to auto-dispatch explanation task: %s",
            experiment_id,
            xai_exc,
        )


async def _is_experiment_cancelled(db: AsyncSession, experiment_id: int) -> bool:
    """Check whether the experiment status was set to CANCELLED in DB."""
    status = await db.scalar(
        select(Experiment.status).where(Experiment.id == experiment_id)
    )
    if status is None:
        return False
    if isinstance(status, ExperimentStatus):
        return status == ExperimentStatus.CANCELLED
    return str(status).lower() == "cancelled"


async def _stop_experiment_cancelled(
    db: AsyncSession,
    exp: Experiment,
    started_at: datetime,
    results: dict[str, Any] | None = None,
) -> None:
    """Stop an experiment cleanly on cooperative cancellation."""
    completed_at = datetime.now(UTC)
    duration_sec = (completed_at - started_at).total_seconds()
    if results is not None:
        try:
            sanitized = _sanitize_for_json(results)
            await update_experiment_results(
                db, exp, sanitized, progress_pct=exp.progress_pct or 0
            )
        except Exception as exc:
            logger.warning(
                "Experiment %d: failed to save partial results on cancel: %s",
                exp.id,
                exc,
            )
    await update_experiment_progress(
        db,
        exp,
        progress_pct=exp.progress_pct or 0,
        log_entry=f"{_make_timestamp()} Experiment cancelled.",
    )
    await update_experiment_status(
        db,
        exp,
        ExperimentStatus.CANCELLED,
        completed_at=completed_at,
        duration_sec=duration_sec,
    )
    logger.info("Experiment %d: stopped cleanly (CANCELLED)", exp.id)


def _build_partial_opt_results(
    exp: Experiment,
    primary_solution: Any,
    district: Any,
    forecast: Any,
    per_algorithm: dict[str, dict[str, Any]],
    pv_factor: float,
    grid_limit_kw: float,
    simulation_row: dict[str, Any],
    total_algos: int,
) -> dict[str, Any]:
    """Assemble results computed so far for partial optimization run."""
    primary_metrics: dict[str, float] = {}

    if primary_solution is not None:
        raw_kpis = _extract_kpis(primary_solution, list(exp.kpi_ids or []))
        primary_metrics = {k: v for k, v in raw_kpis.items() if v is not None}
        for domain_kpi in (
            "aggregator_margin_eur",
            "coordination_savings_eur",
            "bill_baseline_eur",
            "prosumer_bill_eur",
        ):
            if domain_kpi in primary_solution.scalars:
                primary_metrics[domain_kpi] = primary_solution.scalars[domain_kpi]

        chart_data = _solution_chart_data(primary_solution)
        (
            aggregator_chart_data,
            building_chart_data,
            dataframe_rows,
        ) = _serialize_multi_level_data(primary_solution, district, forecast)
    else:
        chart_data = []
        aggregator_chart_data = []
        building_chart_data = {}
        dataframe_rows = []

    primary_status = (
        primary_solution.status.value if primary_solution is not None else "cancelled"
    )
    return {
        "metrics": primary_metrics,
        "chartData": chart_data,
        "aggregatorChartData": aggregator_chart_data,
        "buildingChartData": building_chart_data,
        "buildingNames": ([b.name for b in district.buildings] if district else []),
        "dataframeRows": dataframe_rows,
        "rawOutput": (
            f"Completed {len(per_algorithm)}/{total_algos} algorithm(s). Status: {primary_status}"
        ),
        "perAlgorithm": per_algorithm,
        "environmentConfig": {
            "pvFactor": pv_factor,
            "powerContractKw": grid_limit_kw,
            "simulationRowId": simulation_row.get("id"),
        },
    }


async def _run_innova_m1(
    db: AsyncSession, exp: Experiment, started_at: datetime
) -> None:
    """Innova M1: one installed Korea 2024 checkpoint (inference only), day-D scores vs Nominatie."""
    from datetime import date

    from ezcross_engine.forecasting import innova_m1_data
    from ezcross_engine.forecasting.catalog import INNOVA_M1_MODEL_ID
    from sqlalchemy.orm.attributes import flag_modified

    from app.services import innova_m1_service as m1svc

    cfg = exp.forecast_run_config or {}
    start, end = m1svc.check_test_range(
        date.fromisoformat(cfg["test_start"]) if cfg.get("test_start") else None,
        date.fromisoformat(cfg["test_end"]) if cfg.get("test_end") else None,
    )
    weather_source = m1svc.parse_weather_source(cfg.get("weather_source"))
    choice = m1svc.resolve_checkpoint(
        (cfg.get("model_params") or {}).get(INNOVA_M1_MODEL_ID)
    )
    dataset = (
        await get_dataset_by_id(db, exp.dataset_id)
        if exp.dataset_id is not None
        else None
    )
    if dataset is None or dataset.uploaded_by != exp.created_by:
        raise ValueError(f"Dataset {exp.dataset_id} not found (experiment {exp.id})")
    await update_experiment_progress(
        db,
        exp,
        progress_pct=10,
        log_entry=(
            f"{_make_timestamp()} Loading Innova inputs; every forecast sees only what was issued "
            "before 09:00 Europe/Amsterdam on D-1..."
        ),
    )
    frame, _ = innova_m1_data.inputs(m1svc.m1_paths().data, weighted=choice.weighted)
    m1svc.check_dataset(
        frame,
        UPLOAD_DIR / dataset.file_path,
        time_column=str(cfg.get("time_column") or ""),
        target_column=str(exp.target_column or ""),
        start=start,
        end=end,
    )
    await update_experiment_progress(
        db,
        exp,
        progress_pct=20,
        log_entry=(
            f"{_make_timestamp()} Backtesting {start}..{end}: {choice.cfg_name} "
            f"({choice.filename}), day-D weather {weather_source} (inference only)..."
        ),
    )
    logs: list[str] = []

    def _log(message: str) -> None:
        logs.append(f"{_make_timestamp()} {message}")

    results = m1svc.timed_run(
        start,
        end,
        choice,
        _log,
        weather_source=weather_source,
        primary_metric=str(cfg.get("primary_metric") or "mae"),
    )
    exp.logs = [*exp.logs, *logs]
    flag_modified(exp, "logs")
    await db.commit()
    completed_at = datetime.now(UTC)
    await update_experiment_results(
        db, exp, _sanitize_for_json(results), progress_pct=100
    )
    await update_experiment_status(
        db,
        exp,
        ExperimentStatus.COMPLETED,
        completed_at=completed_at,
        duration_sec=(completed_at - started_at).total_seconds(),
    )


async def run_experiment(experiment_id: int, db: AsyncSession) -> None:
    """Run an experiment end-to-end and persist results.

    Raises:
        RuntimeError: If ezcross-engine is not installed.
        ValueError:   For any missing entity reference.
        Exception:    Re-raised after FAILED status is written to the DB.
    """
    started_at = datetime.now(UTC)
    exp = None

    try:
        # ------------------------------------------------------------------
        # 1. Load experiment, mark RUNNING
        # ------------------------------------------------------------------
        exp = await get_experiment(db, experiment_id)
        if exp is None:
            raise ValueError(f"Experiment {experiment_id} not found")

        if (
            exp.status == ExperimentStatus.CANCELLED
            or str(exp.status).lower() == "cancelled"
        ):
            logger.info("Experiment %d: already CANCELLED, skipping run", experiment_id)
            return

        await update_experiment_status(
            db,
            exp,
            ExperimentStatus.RUNNING,
            started_at=started_at,
        )
        await update_experiment_progress(
            db,
            exp,
            progress_pct=5,
            log_entry=f"{_make_timestamp()} Loading environment data...",
        )
        logger.info("Experiment %d: RUNNING", experiment_id)

        if await _is_experiment_cancelled(db, experiment_id):
            await _stop_experiment_cancelled(db, exp, started_at)
            return

        algorithm_ids: list[str] = list(exp.algorithm_ids or [])
        if not algorithm_ids and exp.service != "forecasting":
            # Forecasting passes exp.algorithm_ids to the workflow itself
            # ("auto" runs the tournament); only optimisation needs a default.
            algorithm_ids = ["rule_based"]

        if exp.engine_id == "metalearn":
            if not METALEARN_AVAILABLE:
                raise RuntimeError(
                    "metalearn is not installed. Run `uv sync` from backend "
                    "to install packages/metalearn."
                )
            raw_config = exp.metalearn_config or {}
            if isinstance(raw_config, str):
                config = json.loads(raw_config)
            else:
                config = dict(raw_config)
            dataset_name = config.get("dataset_name")
            buildings = config.get("buildings")
            if not dataset_name or not buildings:
                raise ValueError(
                    f"Experiment {experiment_id} has engine_id='metalearn' but "
                    "metalearn_config is missing dataset_name/buildings"
                )
            await update_experiment_progress(
                db,
                exp,
                progress_pct=10,
                log_entry=(
                    f"{_make_timestamp()} Running MetaLearn bilevel aggregator "
                    f"(Gurobi) on {len(buildings)} building(s)..."
                ),
            )
            if await _is_experiment_cancelled(db, experiment_id):
                await _stop_experiment_cancelled(db, exp, started_at)
                return
            from app.services.metalearn_aggregator_service import (
                run_metalearn_aggregator,
            )

            metalearn_results = run_metalearn_aggregator(
                dataset_name=dataset_name,
                buildings=buildings,
                random_seed=config.get("random_seed", 42),
                simulation_start_time_step=config.get("simulation_start_time_step", 0),
                simulation_end_time_step=config.get("simulation_end_time_step"),
                episode_time_steps=config.get("episode_time_steps", 96),
                seconds_per_time_step=config.get("seconds_per_time_step", 900),
                grid_nominal_power=config.get("grid_nominal_power", 1000.0),
                time_limit=config.get("time_limit", 200.0),
                mip_gap=config.get("mip_gap"),
                max_episodes=config.get("max_episodes"),
                profile_map=config.get("profile_map"),
            )
            if await _is_experiment_cancelled(db, experiment_id):
                await _stop_experiment_cancelled(
                    db, exp, started_at, results=_sanitize_for_json(metalearn_results)
                )
                return
            completed_at = datetime.now(UTC)
            duration_sec = (completed_at - started_at).total_seconds()
            sanitized_results = _sanitize_for_json(metalearn_results)
            await update_experiment_results(
                db, exp, sanitized_results, progress_pct=100
            )
            await update_experiment_progress(
                db,
                exp,
                progress_pct=100,
                log_entry=(
                    f"{_make_timestamp()} MetaLearn aggregator completed "
                    f"in {duration_sec:.1f}s."
                ),
            )
            await update_experiment_status(
                db,
                exp,
                ExperimentStatus.COMPLETED,
                completed_at=completed_at,
                duration_sec=duration_sec,
            )
            logger.info(
                "Experiment %d: COMPLETED (metalearn) in %.1fs",
                experiment_id,
                duration_sec,
            )
            return

        if not EZCROSS_AVAILABLE:
            raise RuntimeError(
                "ezcross-engine is not installed. Run `uv sync` from backend "
                "to install ../packages/ezcross-engine."
            )

        from ezcross_engine.forecasting.catalog import INNOVA_M1_MODEL_ID

        if exp.service == "forecasting" and list(exp.algorithm_ids or []) == [
            INNOVA_M1_MODEL_ID
        ]:
            await _run_innova_m1(db, exp, started_at)
            logger.info("Experiment %d: COMPLETED (Innova M1)", experiment_id)
            return

        if exp.service == "forecasting":
            has_role_inputs = bool(list(exp.time_series_inputs or []))
            if exp.dataset_id is None and not has_role_inputs:
                raise ValueError(
                    f"Experiment {experiment_id} has no dataset_id or "
                    "time_series_inputs set"
                )
            resolved_inputs = await _resolve_forecast_time_series_inputs(db, exp)
            dataset = None
            if exp.dataset_id is not None:
                dataset = await get_dataset_by_id(db, exp.dataset_id)
                if dataset is None:
                    raise ValueError(
                        f"Dataset {exp.dataset_id} not found "
                        f"(experiment {experiment_id})"
                    )
                if dataset.uploaded_by != exp.created_by:
                    raise ValueError(
                        f"Dataset {exp.dataset_id} is not owned by experiment creator"
                    )
                dataset_path = UPLOAD_DIR / dataset.file_path
            elif resolved_inputs:
                dataset_path = Path(str(resolved_inputs[0]["csv_path"]))
            else:
                raise ValueError(
                    f"Experiment {experiment_id} has no resolvable forecast dataset"
                )
            validation_days = int(
                exp.validation_window_days or exp.forecast_horizon_days or 1
            )
            horizon_steps = exp.forecast_horizon_steps
            await update_experiment_progress(
                db,
                exp,
                progress_pct=55,
                log_entry=(
                    f"{_make_timestamp()} Running dataset-backed forecasting "
                    f"workflow ({validation_days} validation day(s)"
                    f"{_horizon_step_log(horizon_steps)})..."
                ),
            )
            if await _is_experiment_cancelled(db, experiment_id):
                await _stop_experiment_cancelled(db, exp, started_at)
                return

            # Capture workflow logs in memory during execution
            workflow_logs: list[str] = []

            def _log_to_memory(message: str) -> None:
                log_entry = f"{_make_timestamp()} {message}"
                workflow_logs.append(log_entry)

            forecast_results = _run_dataset_forecast(
                exp,
                dataset_path,
                time_series_inputs=resolved_inputs,
                env_latitude=_as_float(getattr(exp, "latitude", None), 0.0) or None,
                env_longitude=_as_float(getattr(exp, "longitude", None), 0.0) or None,
                log_callback=_log_to_memory,
            )
            if dataset is not None and isinstance(forecast_results, dict):
                from app.services.library_service import LibraryService

                forecast_results["dataset_provenance"] = (
                    LibraryService.build_dataset_provenance(dataset)
                )

            # Persist all workflow logs in a single batch
            for log_entry in workflow_logs:
                exp.logs = [*exp.logs, log_entry]
            from sqlalchemy.orm.attributes import flag_modified

            flag_modified(exp, "logs")
            await db.commit()
            if await _is_experiment_cancelled(db, experiment_id):
                await _stop_experiment_cancelled(
                    db, exp, started_at, results=forecast_results
                )
                return
            completed_at = datetime.now(UTC)
            duration_sec = (completed_at - started_at).total_seconds()
            await update_experiment_results(
                db,
                exp,
                forecast_results,
                progress_pct=100,
            )
            await update_experiment_status(
                db,
                exp,
                ExperimentStatus.COMPLETED,
                completed_at=completed_at,
                duration_sec=duration_sec,
            )
            logger.info(
                "Experiment %d: COMPLETED forecasting workflow in %.1fs",
                experiment_id,
                duration_sec,
            )
            from app.services.explanations.service import (
                resolve_explanation_workspace,
            )

            explanation_workspace = await resolve_explanation_workspace(
                db, exp.workspace_id, exp.created_by
            )
            if explanation_workspace is not None:
                _dispatch_auto_explanation(
                    experiment_id=experiment_id,
                    workspace_id=explanation_workspace,
                    owner_id=exp.created_by,
                    service="forecasting",
                    target=str(exp.target_column or "load"),
                )
            return

        # ------------------------------------------------------------------
        # 2. Load environment
        # ------------------------------------------------------------------
        if exp.environment_id is None:
            raise ValueError(f"Experiment {experiment_id} has no environment_id set")

        environment = await get_environment(db, exp.environment_id)
        if environment is None:
            raise ValueError(
                f"Environment {exp.environment_id} not found "
                f"(experiment {experiment_id})"
            )
        if environment.user_id != exp.created_by:
            raise ValueError(
                f"Environment {exp.environment_id} does not belong to experiment "
                f"creator (experiment {experiment_id})"
            )
        environment_metadata: dict[str, Any] = environment.metadata_ or {}
        simulation_row = _first_simulation_row(environment_metadata)
        pv_factor = _as_float(simulation_row.get("pvFactor"), 1.0)
        grid_limit_kw = _as_float(simulation_row.get("powerContract"), 1_000.0)
        if grid_limit_kw <= 0.0:
            grid_limit_kw = 1_000.0

        # ------------------------------------------------------------------
        # 3. Load buildings based on optimization targeting
        # ------------------------------------------------------------------
        db_buildings = await _load_scoped_buildings(db, exp)

        if not db_buildings:
            raise ValueError(
                f"No buildings available for experiment {experiment_id} with "
                f"scope={exp.optimization_scope}, "
                f"building_ids={exp.building_ids}, lec_id={exp.lec_id}"
            )
        engine_buildings: list[EngineBuilding] = []
        demand_profiles: list[tuple[float, ...]] = []
        pv_profiles: list[tuple[float, ...]] = []
        profile_years: list[int] = []
        loaded_profile_count = 0

        for db_bld in db_buildings:
            assets = await get_assets_by_building(db, db_bld.id)
            asset_params_by_id: dict[int, dict[str, Any]] = {}
            for asset in assets:
                asset_params_by_id[asset.id] = await ConfigService.get_scope_map(
                    db,
                    scope="asset",
                    scope_id=asset.id,
                )

            demand_profile = await _latest_profile(
                db,
                building_id=db_bld.id,
                kind=ProfileKind.DEMAND,
            )
            pv_profile = await _latest_profile(
                db,
                building_id=db_bld.id,
                kind=ProfileKind.PV,
            )

            if demand_profile is None:
                demand_values = tuple(0.0 for _ in range(_HORIZON_HOURS))
            else:
                demand_year, demand_values = demand_profile
                loaded_profile_count += 1
                profile_years.append(demand_year)

            if pv_profile is None:
                pv_values = tuple(0.0 for _ in range(_HORIZON_HOURS))
            else:
                pv_year, pv_values = pv_profile
                loaded_profile_count += 1
                profile_years.append(pv_year)
            pv_values = tuple(value * pv_factor for value in pv_values)

            pv_asset = next(
                (asset for asset in assets if asset.asset_type == AssetType.SOLAR_PV),
                None,
            )
            battery_asset = next(
                (asset for asset in assets if asset.asset_type == AssetType.BATTERY),
                None,
            )
            solar_pv = _build_solar_pv(pv_asset) if pv_asset is not None else None
            battery = (
                _build_battery(
                    battery_asset,
                    params=asset_params_by_id.get(battery_asset.id, {}),
                    simulation_row=simulation_row,
                )
                if battery_asset is not None
                else None
            )

            engine_bld = EngineBuilding(
                name=db_bld.name,
                building_type=db_bld.building_type.value,
                floor_area_m2=float(db_bld.floor_area_m2),
                energy_profile=_build_energy_profile(demand_values),
                pv_generation=_build_energy_profile(pv_values)
                if pv_profile is not None or solar_pv is not None
                else None,
                pv=solar_pv,
                battery=battery,
            )
            engine_buildings.append(engine_bld)
            demand_profiles.append(demand_values)
            pv_profiles.append(pv_values)

        if loaded_profile_count == 0:
            logger.warning(
                "Experiment %d: no uploaded building time-series available — using "
                "%d zero-value placeholder hours for all buildings.",
                experiment_id,
                _HORIZON_HOURS,
            )
        else:
            await update_experiment_progress(
                db,
                exp,
                progress_pct=20,
                log_entry=(
                    f"{_make_timestamp()} Loaded {loaded_profile_count} uploaded "
                    "building profile(s)."
                ),
            )
            logger.info(
                "Experiment %d: loaded %d uploaded building profile(s)",
                experiment_id,
                loaded_profile_count,
            )

        # ------------------------------------------------------------------
        # 6. Build District
        # ------------------------------------------------------------------
        district = District(
            name=environment.name,
            buildings=tuple(engine_buildings),
            grid_limit_kw=grid_limit_kw,
            horizon_hours=_HORIZON_HOURS,
        )

        await update_experiment_progress(
            db,
            exp,
            progress_pct=30,
            log_entry=f"{_make_timestamp()} Running optimisation...",
        )
        logger.info(
            "Experiment %d: district built with %d building(s)",
            experiment_id,
            district.n_buildings,
        )

        # ------------------------------------------------------------------
        # 7. Run each requested algorithm
        # ------------------------------------------------------------------
        total_algos = len(algorithm_ids)
        per_algorithm: dict[str, dict[str, Any]] = {}
        first_solution: Any = None

        # Forecast → optimization coupling: when an upstream forecasting
        # experiment is referenced, use its forecast (at the chosen quantile)
        # as the demand profile instead of the uploaded building profiles.
        coupled_demand = await _coupled_demand_values(db, exp)
        await update_experiment_progress(
            db,
            exp,
            progress_pct=15,
            log_entry=f"{_make_timestamp()} Resolving {len(db_buildings)} building profile(s)...",
        )

        demand_values = (
            coupled_demand
            if coupled_demand is not None
            else _sum_profiles(demand_profiles)
        )

        # Day-Ahead Aggregator price profile
        price_profile_result = _resolve_day_ahead_price_profile(environment)
        if price_profile_result is not None:
            await update_experiment_progress(
                db,
                exp,
                progress_pct=25,
                log_entry=(
                    f"{_make_timestamp()} Loaded custom Day-Ahead price profile "
                    f"({len(price_profile_result[0])} steps, {price_profile_result[1]}m cadence)."
                ),
            )
            logger.info(
                "Experiment %d: loaded custom wholesale Day-Ahead price profile (%d steps, %dm cadence).",
                experiment_id,
                len(price_profile_result[0]),
                price_profile_result[1],
            )
        else:
            await update_experiment_progress(
                db,
                exp,
                progress_pct=25,
                log_entry=f"{_make_timestamp()} Using default Day-Ahead wholesale price profile.",
            )
            logger.info(
                "Experiment %d: using default Day-Ahead wholesale pricing profile.",
                experiment_id,
            )

        price_values = (
            price_profile_result[0] if price_profile_result is not None else None
        )
        cadence_minutes = (
            price_profile_result[1] if price_profile_result is not None else 60
        )

        forecast = _build_forecast(
            demand_values=demand_values,
            pv_values=_sum_profiles(pv_profiles),
            year=max(profile_years) if profile_years else 2024,
            price_values=price_values,
            cadence_minutes=cadence_minutes,
        )

        await update_experiment_progress(
            db,
            exp,
            progress_pct=35,
            log_entry=f"{_make_timestamp()} Built forecast bundle ({len(demand_values)} steps at {cadence_minutes}m cadence).",
        )
        resolved_params: dict[str, Any] = {}
        try:
            scope_map = await ConfigService.get_scope_map(
                db, scope="environment", scope_id=environment.id
            )
            for k in (
                "dynamic_tariff_tiers",
                "delta_pi_exp",
                "pi_baseline",
                "c_deg",
                "max_peak_hours",
                "grid_nominal_power",
            ):
                if k in scope_map:
                    resolved_params[k] = scope_map[k]
        except Exception:
            pass

        env_meta = (
            getattr(environment, "metadata_", None)
            or getattr(environment, "metadata", None)
            or {}
        )
        for k in (
            "dynamic_tariff_tiers",
            "delta_pi_exp",
            "pi_baseline",
            "c_deg",
            "max_peak_hours",
            "grid_nominal_power",
        ):
            if k in env_meta:
                resolved_params[k] = env_meta[k]

        scenario = Scenario(
            name=environment.name,
            district=district,
            forecasts=forecast,
            horizon_hours=district.horizon_hours,
            runtime_cadence_minutes=forecast.demand.cadence_minutes,
            metadata=resolved_params,
        )

        for idx, alg_id in enumerate(algorithm_ids):
            if await _is_experiment_cancelled(db, experiment_id):
                partial_res = (
                    _build_partial_opt_results(
                        exp,
                        first_solution,
                        district,
                        forecast,
                        per_algorithm,
                        pv_factor,
                        grid_limit_kw,
                        simulation_row,
                        total_algos,
                    )
                    if (per_algorithm or first_solution is not None)
                    else None
                )
                await _stop_experiment_cancelled(
                    db, exp, started_at, results=partial_res
                )
                return
            progress_start = 35 + int(55 * idx / total_algos)
            await update_experiment_progress(
                db,
                exp,
                progress_pct=progress_start,
                log_entry=(
                    f"{_make_timestamp()} Running algorithm {alg_id!r} "
                    f"({idx + 1}/{total_algos})..."
                ),
            )
            logger.info(
                "Experiment %d: running algorithm %r (%d/%d)",
                experiment_id,
                alg_id,
                idx + 1,
                total_algos,
            )

            try:
                solution = run_optimization(
                    scenario,
                    algorithm=alg_id,
                )
            except Exception as alg_exc:
                logger.warning(
                    "Experiment %d: algorithm %r raised %s — recorded as error",
                    experiment_id,
                    alg_id,
                    alg_exc,
                )
                per_algorithm[alg_id] = {
                    "status": "error",
                    "kpis": {},
                    "error": str(alg_exc),
                }
                continue
            if first_solution is None:
                first_solution = solution

            kpi_values = _extract_kpis(solution, list(exp.kpi_ids or []))
            per_algorithm[alg_id] = {
                "status": solution.status.value,
                "kpis": {k: v for k, v in kpi_values.items() if v is not None},
                "solver": solution.metadata.solver,
            }

            # Progress: 30 % base + up to 60 % spread across algorithms
            progress = 30 + int(60 * (idx + 1) / total_algos)
            await update_experiment_progress(
                db,
                exp,
                progress_pct=progress,
                log_entry=(
                    f"{_make_timestamp()} Algorithm {alg_id!r} completed "
                    f"(status={solution.status.value})"
                ),
            )
            if await _is_experiment_cancelled(db, experiment_id):
                partial_res = _build_partial_opt_results(
                    exp,
                    first_solution,
                    district,
                    forecast,
                    per_algorithm,
                    pv_factor,
                    grid_limit_kw,
                    simulation_row,
                    total_algos,
                )
                await _stop_experiment_cancelled(
                    db, exp, started_at, results=partial_res
                )
                return

        # ------------------------------------------------------------------
        # 8 & 9. Build results dict
        # ------------------------------------------------------------------
        primary_solution = first_solution
        primary_metrics: dict[str, float] = {}

        if primary_solution is not None:
            raw_kpis = _extract_kpis(primary_solution, list(exp.kpi_ids or []))
            primary_metrics = {k: v for k, v in raw_kpis.items() if v is not None}
            for domain_kpi in (
                "aggregator_margin_eur",
                "coordination_savings_eur",
                "bill_baseline_eur",
                "prosumer_bill_eur",
            ):
                if domain_kpi in primary_solution.scalars:
                    primary_metrics[domain_kpi] = primary_solution.scalars[domain_kpi]

            chart_data = _solution_chart_data(primary_solution)
            (
                aggregator_chart_data,
                building_chart_data,
                dataframe_rows,
            ) = _serialize_multi_level_data(primary_solution, district, forecast)
        else:
            chart_data = []
            aggregator_chart_data = []
            building_chart_data = {}
            dataframe_rows = []

        completed_at = datetime.now(UTC)
        duration_sec = (completed_at - started_at).total_seconds()

        primary_status = (
            primary_solution.status.value if primary_solution is not None else "error"
        )
        results: dict[str, Any] = {
            "metrics": primary_metrics,
            "chartData": chart_data,
            "aggregatorChartData": aggregator_chart_data,
            "buildingChartData": building_chart_data,
            "buildingNames": ([b.name for b in district.buildings] if district else []),
            "dataframeRows": dataframe_rows,
            "rawOutput": (
                f"Completed {total_algos} algorithm(s). Status: {primary_status}"
            ),
            "perAlgorithm": per_algorithm,
            "environmentConfig": {
                "pvFactor": pv_factor,
                "powerContractKw": grid_limit_kw,
                "simulationRowId": simulation_row.get("id"),
            },
        }

        # ------------------------------------------------------------------
        # 10. Persist results + mark COMPLETED
        # ------------------------------------------------------------------
        sanitized_results = _sanitize_for_json(results)
        await update_experiment_results(db, exp, sanitized_results, progress_pct=100)
        await update_experiment_progress(
            db,
            exp,
            progress_pct=100,
            log_entry=f"{_make_timestamp()} Optimisation completed successfully in {duration_sec:.1f}s.",
        )
        if await _is_experiment_cancelled(db, experiment_id):
            await _stop_experiment_cancelled(db, exp, started_at, results=results)
            return

        await update_experiment_status(
            db,
            exp,
            ExperimentStatus.COMPLETED,
            completed_at=completed_at,
            duration_sec=duration_sec,
        )
        logger.info(
            "Experiment %d: COMPLETED in %.1fs",
            experiment_id,
            duration_sec,
        )

    except Exception as exc:
        completed_at = datetime.now(UTC)
        duration_sec = (completed_at - started_at).total_seconds()
        logger.exception("Experiment %d: FAILED — %s", experiment_id, exc)

        if exp is not None:
            if (
                await _is_experiment_cancelled(db, experiment_id)
                or (
                    isinstance(exp.status, ExperimentStatus)
                    and exp.status == ExperimentStatus.CANCELLED
                )
                or str(exp.status).lower() == "cancelled"
            ):
                logger.info(
                    "Experiment %d: was CANCELLED, not overwriting with FAILED",
                    experiment_id,
                )
                if exp.completed_at is None:
                    exp.completed_at = completed_at
                    exp.duration_sec = duration_sec
                    await db.commit()
            else:
                await update_experiment_status(
                    db,
                    exp,
                    ExperimentStatus.FAILED,
                    error_message=str(exc),
                    completed_at=completed_at,
                    duration_sec=duration_sec,
                )
                try:
                    owner_id = getattr(exp, "created_by", None)
                    if isinstance(owner_id, int) and not isinstance(owner_id, bool):
                        await AlertRuleService.evaluate_and_notify(
                            db,
                            user_id=owner_id,
                            rule_type="run_failed",
                            metric="status",
                            value=1.0,
                            title=f"Experiment failed: {exp.name}",
                            body=str(exc)[:300],
                            workspace_id=exp.workspace_id,
                            environment_id=exp.environment_id,
                            metadata={
                                "experiment_id": exp.id,
                                "href": f"/experiments/{exp.id}/results",
                            },
                            auto_notify_if_no_rule=True,
                        )
                except Exception as alert_exc:
                    logger.warning(
                        "Experiment %d: failed-run alert notification skipped: %s",
                        experiment_id,
                        alert_exc,
                    )
        raise
