"""Comprehensive demo seed — idempotent.

Creates:
  - demo user  (demo@digires.eu / demo1234)
  - "Real-Data MILP" environment  (linked to workspace)
  - Building, demand + PV timeseries (from fixtures/real_milp/*.csv)
  - 2 Scenarios (Rule-Based + MILP) each with 1 Strategy and 1 completed Simulation
  - AlgorithmComparison record (PENDING)

Run:
  cd backend && unset DATABASE_URL && python -m app.seed_demo
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import math
import os
import pickle
import re
import shutil
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.models.algorithm_comparison import AlgorithmComparison
from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.dataset import Dataset
from app.models.enums import (
    AlgorithmType,
    AssetType,
    BuildingType,
    ComparisonStatus,
    Country,
    DatasetCategory,
    EnvironmentType,
    ExperimentStatus,
    FileType,
    ProfileKind,
    Role,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
    WorkspaceRole,
)
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.explanation_artifact import ExplanationArtifact
from app.models.lec import LEC
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.library_service import UPLOAD_DIR, LibraryService
from app.services.schedule_service import compute_next_schedule_run

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "real_milp"
DEMAND_CSV = FIXTURES_DIR / "demand_kw.csv"
PV_CSV = FIXTURES_DIR / "pv_kw.csv"
FORECAST_CSV = (
    Path(__file__).resolve().parent.parent / "data_with_avg_weather_openmeteo.csv"
)

_DEMO_EMAIL = "demo@digires.eu"
_WORKSPACE_NAME = "DigiRES Demo"
_WORKSPACE_SLUG = "digires-demo"
_ENV_NAME = "Real-Data MILP"
_LEC_ENV_NAME = "LEC Template"
_LEC_NAME = "Demo LEC"
_BUILDING_NAME = "Building F (Office)"
_LEGACY_ENV_NAME = "TROEF Real-Data MILP"
_LEGACY_LEC_ENV_NAME = "TROEF LEC Template"
_LEGACY_LEC_NAME = "Demo TROEF LEC"
_LEC_BUILDING_NAMES = ("North Office", "South Housing")
_FORECAST_DATASET_NAME = "data_with_avg_weather_openmeteo"
_FORECAST_MODEL_IDS = {
    "tide": "innova-tide-load-v1",
    "lstm": "innova-lstm-load-v1",
    "gru": "innova-gru-load-v1",
    "xgboost": "innova-xgboost-load-v1",
}

_PV_FACTOR = 3.0
_YEAR = 2021
_BAT_CAPACITY_KWH = 200.0
_BAT_POWER_KW = 100.0
_SOC_MIN = 0.20
_SOC_MAX = 0.90
_SOC_INITIAL = 0.50
_CHARGE_EFF = 0.95
_DISCHARGE_EFF = 0.95
_POWER_CONTRACT_KW = 100.0
_LEC_TRANSFORMER_CAPACITY_KW = 220.0


# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------


def _slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _read_profile_csv(path: Path, col: str) -> tuple[int, list[float]]:
    rows: list[float] = []
    year: int | None = None
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw_ts = row.get("timestamp") or row.get("Timestamp") or ""
            if year is None and raw_ts:
                try:
                    year = datetime.fromisoformat(raw_ts.replace(" ", "T")).year
                except ValueError:
                    pass
            rows.append(float(row[col]))
    return year or _YEAR, rows


def _synthetic_profiles(year: int) -> tuple[list[float], list[float]]:
    """Generate 8760 hourly demand and PV kW profiles for `year`.

    Demand: office building pattern — weekday 08-18 peak load with seasonal
    envelope, near-zero nights/weekends.
    PV: simplified clear-sky model — sinusoidal day/season envelope, zero at night.
    """
    demand: list[float] = []
    pv: list[float] = []

    hour_of_year = 0
    for doy in range(365):
        # day-of-year → actual date
        import datetime as _dt

        current = _dt.date(year, 1, 1) + _dt.timedelta(days=doy)
        weekday = current.weekday()  # 0=Mon … 6=Sun
        # Seasonal factor: peaks in winter for demand, summer for PV
        season_demand = 1.0 + 0.3 * math.cos(2 * math.pi * (doy - 335) / 365)
        season_pv = 0.5 + 0.5 * math.sin(math.pi * doy / 365)  # 0 in Jan, 1 in Jul

        is_weekday = weekday < 5
        for h in range(24):
            # ── Demand ──
            if is_weekday and 7 <= h < 19:
                # Office hours: ramp up 07-09, plateau 09-17, ramp down 17-19
                if h < 9:
                    occ = (h - 7) / 2.0
                elif h < 17:
                    occ = 1.0
                else:
                    occ = (19 - h) / 2.0
                base_load = 55.0 * occ + 10.0  # 10 kW baseline always on
            else:
                base_load = 8.0  # standby at night / weekend
            d_val = (
                base_load * season_demand * (1 + 0.05 * math.sin(hour_of_year * 0.17))
            )
            demand.append(round(max(d_val, 0.0), 2))

            # ── PV (clear-sky sinusoidal) ──
            # Solar noon at h=12; sunrise ~6, sunset ~18 in mid-year
            sunrise = 6 - season_pv * 2  # 4 in summer, 6 in winter
            sunset = 18 + season_pv * 2  # 20 in summer, 18 in winter
            if sunrise < h < sunset:
                angle = math.pi * (h - sunrise) / (sunset - sunrise)
                peak_kw = 80.0 * season_pv  # up to 80 kW peak in summer
                pv_val = peak_kw * math.sin(angle) ** 1.5
            else:
                pv_val = 0.0
            pv.append(round(max(pv_val, 0.0), 2))
            hour_of_year += 1

    # Trim/pad to exactly 8760
    demand = demand[:8760]
    pv = pv[:8760]
    return demand, pv


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


async def _upsert_user(db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.email == _DEMO_EMAIL))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            email=_DEMO_EMAIL,
            password_hash=hash_password("demo1234"),
            name="Demo User",
            role=Role.PROSUMER,
            country=Country.NL,
        )
        db.add(user)
        await db.flush()
        print(f"  ✓ Created user  {_DEMO_EMAIL}")
    else:
        print(f"  · User exists   {_DEMO_EMAIL}")
    return user


async def _upsert_workspace(db: AsyncSession, owner: User) -> Workspace:
    result = await db.execute(
        select(Workspace).where(Workspace.slug == _WORKSPACE_SLUG)
    )
    ws = result.scalar_one_or_none()
    if ws is None:
        ws = Workspace(
            name=_WORKSPACE_NAME,
            slug=_WORKSPACE_SLUG,
            description="Demo workspace pre-loaded with district data.",
            owner_id=owner.id,
        )
        db.add(ws)
        await db.flush()
        print(f"  ✓ Created workspace  '{_WORKSPACE_NAME}'")
    else:
        print(f"  · Workspace exists   '{_WORKSPACE_NAME}'")

    # Ensure owner is a member
    mem_result = await db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id,
            WorkspaceMember.user_id == owner.id,
        )
    )
    if mem_result.scalar_one_or_none() is None:
        db.add(
            WorkspaceMember(
                workspace_id=ws.id,
                user_id=owner.id,
                role=WorkspaceRole.ADMIN,
            )
        )
        await db.flush()

    return ws


async def _upsert_forecasting_dataset(db: AsyncSession, user: User) -> Dataset | None:
    if not FORECAST_CSV.exists():
        print(f"  ⚠ Forecasting CSV not found: {FORECAST_CSV}")
        return None

    dest_dir = UPLOAD_DIR / "users" / str(user.id) / "datasets"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / FORECAST_CSV.name
    shutil.copyfile(FORECAST_CSV, dest_path)
    relative_path = str(dest_path.relative_to(UPLOAD_DIR))

    result = await db.execute(
        select(Dataset).where(
            Dataset.uploaded_by == user.id,
            Dataset.name == _FORECAST_DATASET_NAME,
        )
    )
    dataset = result.scalar_one_or_none()
    fields = {
        "workspace_id": None,
        "description": (
            "Hourly forecasting demo data with target columns and weather/time "
            "covariates for the experiment wizard."
        ),
        "file_type": FileType.CSV,
        "category": DatasetCategory.DEMAND,
        "file_path": relative_path,
        "file_size_bytes": dest_path.stat().st_size,
        "row_count": LibraryService.count_csv_rows(dest_path),
        "metadata_": LibraryService.extract_csv_metadata(dest_path),
        "tags": ["forecasting", "covariates", "demo"],
        "uploaded_by": user.id,
    }

    if dataset is None:
        dataset = Dataset(name=_FORECAST_DATASET_NAME, **fields)
        db.add(dataset)
        await db.flush()
        print(f"  ✓ Created dataset  '{_FORECAST_DATASET_NAME}'")
    else:
        for attr, value in fields.items():
            setattr(dataset, attr, value)
        await db.flush()
        print(f"  · Dataset exists   '{_FORECAST_DATASET_NAME}'")
    return dataset


def _trusted_model_dir() -> Path:
    configured = os.getenv("EZCROSS_MODEL_DIR")
    return Path(configured) if configured else Path.cwd() / "model-artifacts"


def _upsert_forecasting_model_artifacts() -> Path:
    model_root = _trusted_model_dir()
    model_root.mkdir(parents=True, exist_ok=True)
    created_at = datetime(2026, 5, 1, tzinfo=UTC).isoformat()
    for algorithm_id, model_id in _FORECAST_MODEL_IDS.items():
        model_dir = model_root / model_id
        if (model_dir / "model.json").exists():
            continue
        model_dir.mkdir(parents=True, exist_ok=True)
        artifact = {
            "model_id": model_id,
            "algorithm_id": algorithm_id,
            "target_role": "load",
            "demo": True,
        }
        artifact_bytes = pickle.dumps(artifact)
        artifact_path = model_dir / "model.pkl"
        artifact_path.write_bytes(artifact_bytes)
        manifest = {
            "model_id": model_id,
            "model_name": f"Innova {algorithm_id.upper()} Load",
            "model_version": 1,
            "algorithm_id": algorithm_id,
            "target_role": "load",
            "resolution_minutes": 60,
            "horizon_steps": 24,
            "created_at": created_at,
            "artifact": "model.pkl",
            "artifact_sha256": hashlib.sha256(artifact_bytes).hexdigest(),
            "feature_columns": ["load", "temperature_2m", "price"],
            "time_column": "DateTime",
            "input_chunk_length": 168,
            "output_chunk_length": 24,
            "compatible_engine_version": "0.1.0",
        }
        (model_dir / "model.json").write_text(json.dumps(manifest, indent=2))
    return model_root


async def _upsert_environment(
    db: AsyncSession, user: User, workspace: Workspace
) -> Environment:
    result = await db.execute(
        select(Environment).where(
            Environment.name == _ENV_NAME,
            Environment.user_id == user.id,
        )
    )
    env = result.scalar_one_or_none()
    if env is None:
        result = await db.execute(
            select(Environment).where(
                Environment.name == _LEGACY_ENV_NAME,
                Environment.user_id == user.id,
            )
        )
        env = result.scalar_one_or_none()
        if env is not None:
            env.name = _ENV_NAME

    meta = {
        "source": "results_comparison.ipynb",
        "source_building_id": 3,
        "source_building_name": "F",
        "source_sim_id": 90,
        "source_sim_description": "f 2021 p3 bat200 — high PV + storage",
        "year": _YEAR,
        "pv_factor": _PV_FACTOR,
        "algorithm_cases": ["rule_based", "milp", "rolling_mpc"],
        "building_info": {
            "name": _BUILDING_NAME,
            "groupBuildingId": "",
            "address": "Eindhoven, Netherlands",
            "useThermalDemand": False,
            "parameterFileName": "",
            "weatherAddress": "Eindhoven Airport",
            "retrofitPackage": "Basecase",
            "retrofitParameters": "5.25,3.5,1.43,0.5",
        },
        "canvas_state": {
            "hasPv": True,
            "hasBess": True,
            "hasHeatPump": False,
            "hasBoiler": False,
            "nodeStates": {
                "pv": {
                    "enabled": True,
                    "capacity_kw": 100.0,
                    "storage_kwh": 0.0,
                    "efficiency": 1.0,
                    "pv_factor": _PV_FACTOR,
                    "pv_file_name": "pv_kw.csv",
                },
                "bess": {
                    "enabled": True,
                    "capacity_kw": _BAT_POWER_KW,
                    "storage_kwh": _BAT_CAPACITY_KWH,
                    "efficiency": _CHARGE_EFF,
                    "soc_min": _SOC_MIN * 100,
                    "soc_max": _SOC_MAX * 100,
                    "initial_soc": _SOC_INITIAL * 100,
                    "charge_efficiency": _CHARGE_EFF * 100,
                    "discharge_efficiency": _DISCHARGE_EFF * 100,
                    "power_contract_kw": _POWER_CONTRACT_KW,
                },
                "elecDemand": {
                    "enabled": True,
                    "capacity_kw": 0.0,
                    "storage_kwh": 0.0,
                    "efficiency": 1.0,
                    "demand_profile_file_name": "demand_kw.csv",
                },
            },
            "nodePositions": {},
        },
        "asset_files": {
            "electricity_demand_csv": {"name": "demand_kw.csv", "kind": "demand"},
            "pv_generation_csv": {"name": "pv_kw.csv", "kind": "production"},
        },
        "simulation_rows": [
            {
                "id": "1",
                "description": "Rule-Based",
                "year": str(_YEAR),
                "isThermal": "0",
                "retrofitPackage": "basecase",
                "retrofitParameters": "5.25,3.5,1.43,0.5",
                "pvFactor": f"{_PV_FACTOR:.2f}",
                "batteryCapacity": f"{_BAT_CAPACITY_KWH:.2f}",
                "batteryScale": "0.40",
                "batteryCycle": "1",
                "batteryUse": "100.00",
                "batteryRate": f"{_BAT_POWER_KW:.2f}",
                "socMin": f"{_SOC_MIN * 100:.2f}",
                "socMax": f"{_SOC_MAX * 100:.2f}",
                "socLast": f"{_SOC_INITIAL * 100:.2f}",
                "powerContract": f"{_POWER_CONTRACT_KW:.2f}",
                "chargeEff": f"{_CHARGE_EFF * 100:.2f}",
                "dischargeEff": f"{_DISCHARGE_EFF * 100:.2f}",
                "status": "pending",
            },
            {
                "id": "2",
                "description": "Yearly MILP",
                "year": str(_YEAR),
                "isThermal": "0",
                "retrofitPackage": "basecase",
                "retrofitParameters": "5.25,3.5,1.43,0.5",
                "pvFactor": f"{_PV_FACTOR:.2f}",
                "batteryCapacity": f"{_BAT_CAPACITY_KWH:.2f}",
                "batteryScale": "1.00",
                "batteryCycle": "1",
                "batteryUse": "100.00",
                "batteryRate": f"{_BAT_POWER_KW:.2f}",
                "socMin": f"{_SOC_MIN * 100:.2f}",
                "socMax": f"{_SOC_MAX * 100:.2f}",
                "socLast": f"{_SOC_INITIAL * 100:.2f}",
                "powerContract": f"{_POWER_CONTRACT_KW:.2f}",
                "chargeEff": f"{_CHARGE_EFF * 100:.2f}",
                "dischargeEff": f"{_DISCHARGE_EFF * 100:.2f}",
                "status": "pending",
            },
            {
                "id": "3",
                "description": "Rolling MPC (24h / 4h step)",
                "year": str(_YEAR),
                "isThermal": "0",
                "retrofitPackage": "basecase",
                "retrofitParameters": "5.25,3.5,1.43,0.5",
                "pvFactor": f"{_PV_FACTOR:.2f}",
                "batteryCapacity": f"{_BAT_CAPACITY_KWH:.2f}",
                "batteryScale": "0.80",
                "batteryCycle": "1",
                "batteryUse": "100.00",
                "batteryRate": f"{_BAT_POWER_KW:.2f}",
                "socMin": f"{_SOC_MIN * 100:.2f}",
                "socMax": f"{_SOC_MAX * 100:.2f}",
                "socLast": f"{_SOC_INITIAL * 100:.2f}",
                "powerContract": f"{_POWER_CONTRACT_KW:.2f}",
                "chargeEff": f"{_CHARGE_EFF * 100:.2f}",
                "dischargeEff": f"{_DISCHARGE_EFF * 100:.2f}",
                "status": "pending",
            },
        ],
        "visualization_run": {
            "algorithm": "Yearly MILP",
            "selectedKpis": ["SC", "SS", "BESS", "FP", "Cap", "Cost"],
            "selectedIds": ["1", "2"],
        },
    }

    if env is None:
        env = Environment(
            name=_ENV_NAME,
            description=(
                "Real measured demand + PV data from building F (2021). "
                "Used for algorithm comparison: rule-based vs yearly MILP vs "
                "rolling MPC."
            ),
            environment_type=EnvironmentType.BUILDING,
            country=Country.NL,
            latitude=51.442,
            longitude=5.479,
            user_id=user.id,
            workspace_id=workspace.id,
            metadata_=meta,
        )
        db.add(env)
        await db.flush()
        print(f"  ✓ Created environment  '{_ENV_NAME}'")
    else:
        env.workspace_id = workspace.id
        env.metadata_ = meta
        print(f"  · Environment exists   '{_ENV_NAME}'")

    return env


async def _upsert_building(db: AsyncSession, env_id: int) -> Building:
    result = await db.execute(select(Building).where(Building.environment_id == env_id))
    building = result.scalar_one_or_none()
    fields = dict(
        name=_BUILDING_NAME,
        building_type=BuildingType.OFFICE,
        floor_area_m2=1200.0,
        num_floors=3,
        construction_year=2010,
        height_m=10.5,
        latitude=51.442,
        longitude=5.479,
        connected_to_network=True,
        electricity_demand_kwh_m2_yr=95.0,
        heating_demand_kwh_m2_yr=60.0,
        cooling_demand_kwh_m2_yr=15.0,
    )
    if building is None:
        building = Building(environment_id=env_id, **fields)
        db.add(building)
        await db.flush()
        print(f"  ✓ Created building  '{_BUILDING_NAME}'")
    else:
        for attr, val in fields.items():
            setattr(building, attr, val)
        print(f"  · Building exists   '{_BUILDING_NAME}'")
    return building


async def _upsert_named_building(
    db: AsyncSession,
    env_id: int,
    *,
    name: str,
    building_type: BuildingType,
    floor_area_m2: float,
    latitude: float,
    longitude: float,
    electricity_demand_kwh_m2_yr: float,
) -> Building:
    result = await db.execute(
        select(Building).where(
            Building.environment_id == env_id,
            Building.name == name,
        )
    )
    building = result.scalar_one_or_none()
    fields = dict(
        name=name,
        building_type=building_type,
        floor_area_m2=floor_area_m2,
        num_floors=3,
        construction_year=2015,
        height_m=10.0,
        latitude=latitude,
        longitude=longitude,
        connected_to_network=True,
        electricity_demand_kwh_m2_yr=electricity_demand_kwh_m2_yr,
        heating_demand_kwh_m2_yr=55.0,
        cooling_demand_kwh_m2_yr=12.0,
    )
    if building is None:
        building = Building(environment_id=env_id, **fields)
        db.add(building)
        await db.flush()
        print(f"  ✓ Created LEC building  '{name}'")
    else:
        for attr, val in fields.items():
            setattr(building, attr, val)
        print(f"  · LEC building exists   '{name}'")
    return building


async def _upsert_asset(
    db: AsyncSession,
    *,
    environment_id: int,
    building_id: int,
    name: str,
    asset_type: AssetType,
    capacity_kw: float,
    storage_kwh: float | None = None,
    efficiency: float | None = None,
) -> Asset:
    result = await db.execute(
        select(Asset).where(
            Asset.environment_id == environment_id,
            Asset.building_id == building_id,
            Asset.name == name,
        )
    )
    asset = result.scalar_one_or_none()
    fields = dict(
        name=name,
        asset_type=asset_type,
        capacity_kw=capacity_kw,
        storage_kwh=storage_kwh,
        efficiency=efficiency,
        metadata_={"seed": "lec_template"},
        environment_id=environment_id,
        building_id=building_id,
    )
    if asset is None:
        asset = Asset(**fields)
        db.add(asset)
        await db.flush()
        print(f"  ✓ Created asset  '{name}'")
    else:
        for attr, val in fields.items():
            setattr(asset, attr, val)
        print(f"  · Asset exists   '{name}'")
    return asset


def _scale_profile(values: list[float], scale: float) -> list[float]:
    return [round(value * scale, 4) for value in values]


def _lec_topology_rows(
    buildings: list[Building],
    *,
    individual: bool,
) -> list[dict[str, float | int | str]]:
    rows: list[dict[str, float | int | str]] = []
    for index, building in enumerate(buildings):
        has_battery = index == 0 or individual
        battery_capacity = 120.0 if has_battery else 0.0
        battery_power = 55.0 if has_battery else 0.0
        ph_limit = 95.0 if individual else _LEC_TRANSFORMER_CAPACITY_KW
        rows.append(
            {
                "bus": index + 1,
                "name": building.name,
                "ps_limit_kw": _LEC_TRANSFORMER_CAPACITY_KW,
                "ph_limit_kw": ph_limit,
                "soc_ini_pct": 50.0,
                "soc_max_pct": 90.0,
                "soc_min_pct": 10.0,
                "pess_limit_kw": battery_power,
                "battery_capacity_kwh": battery_capacity,
                "e_cycle": 1.0 if has_battery else 0.0,
                "pess_ramp_kw": battery_power,
                "eff_ch_pct": 95.0,
                "eff_dis_pct": 95.0,
            }
        )
    return rows


async def _upsert_lec_environment(
    db: AsyncSession,
    user: User,
    workspace: Workspace,
) -> Environment:
    result = await db.execute(
        select(Environment).where(
            Environment.name == _LEC_ENV_NAME,
            Environment.user_id == user.id,
        )
    )
    env = result.scalar_one_or_none()
    if env is None:
        result = await db.execute(
            select(Environment).where(
                Environment.name == _LEGACY_LEC_ENV_NAME,
                Environment.user_id == user.id,
            )
        )
        env = result.scalar_one_or_none()
        if env is not None:
            env.name = _LEC_ENV_NAME
    meta = {
        "source": "seed_demo.py",
        "template": "lec",
        "year": _YEAR,
        "lec_simulation_rows": [
            {
                "id": "lec-1",
                "description": "Group balancing",
                "network": "Group",
                "psLimitScale": "1.00",
                "pvScale": "1.00",
                "pdScale": "1.00",
                "ecScale": "1.00",
                "pessLimitScale": "1.00",
                "pessRampScale": "1.00",
                "ratioBessUsed": "1.00",
            },
            {
                "id": "lec-2",
                "description": "Individual buses",
                "network": "Individual",
                "psLimitScale": "1.00",
                "pvScale": "1.10",
                "pdScale": "1.00",
                "ecScale": "1.00",
                "pessLimitScale": "1.00",
                "pessRampScale": "1.00",
                "ratioBessUsed": "1.00",
            },
        ],
    }
    if env is None:
        env = Environment(
            name=_LEC_ENV_NAME,
            description=(
                "Default Local Energy Community template with two buildings, "
                "PV, BESS, district topologies, and runnable LEC simulations."
            ),
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            latitude=51.442,
            longitude=5.479,
            user_id=user.id,
            workspace_id=workspace.id,
            metadata_=meta,
        )
        db.add(env)
        await db.flush()
        print(f"  ✓ Created LEC environment  '{_LEC_ENV_NAME}'")
    else:
        env.workspace_id = workspace.id
        env.environment_type = EnvironmentType.LEC
        env.country = Country.NL
        env.metadata_ = meta
        print(f"  · LEC environment exists   '{_LEC_ENV_NAME}'")
    return env


async def _upsert_lec(
    db: AsyncSession,
    env_id: int,
    buildings: list[Building],
) -> LEC:
    result = await db.execute(
        select(LEC).where(
            LEC.environment_id == env_id,
            LEC.name == _LEC_NAME,
        )
    )
    lec = result.scalar_one_or_none()
    if lec is None:
        result = await db.execute(
            select(LEC).where(
                LEC.environment_id == env_id,
                LEC.name == _LEGACY_LEC_NAME,
            )
        )
        lec = result.scalar_one_or_none()
        if lec is not None:
            lec.name = _LEC_NAME
    topologies = {
        "Group": _lec_topology_rows(buildings, individual=False),
        "Individual": _lec_topology_rows(buildings, individual=True),
    }
    if lec is None:
        lec = LEC(
            environment_id=env_id,
            name=_LEC_NAME,
            description="Seeded default LEC for workflow testing.",
            transformer_capacity_kw=_LEC_TRANSFORMER_CAPACITY_KW,
            topologies=topologies,
        )
        db.add(lec)
        await db.flush()
        print(f"  ✓ Created LEC  '{_LEC_NAME}'")
    else:
        lec.description = "Seeded default LEC for workflow testing."
        lec.transformer_capacity_kw = _LEC_TRANSFORMER_CAPACITY_KW
        lec.topologies = topologies
        print(f"  · LEC exists   '{_LEC_NAME}'")

    for building in buildings:
        if building.lec_id != lec.id:
            building.lec_id = lec.id
            await db.flush()
    return lec


async def _seed_lec_template(
    db: AsyncSession,
    user: User,
    workspace: Workspace,
    demand_values: list[float],
    pv_values: list[float],
    year: int,
) -> tuple[Environment, LEC]:
    env = await _upsert_lec_environment(db, user, workspace)
    buildings = [
        await _upsert_named_building(
            db,
            env.id,
            name=_LEC_BUILDING_NAMES[0],
            building_type=BuildingType.OFFICE,
            floor_area_m2=950.0,
            latitude=51.443,
            longitude=5.479,
            electricity_demand_kwh_m2_yr=90.0,
        ),
        await _upsert_named_building(
            db,
            env.id,
            name=_LEC_BUILDING_NAMES[1],
            building_type=BuildingType.RESIDENTIAL,
            floor_area_m2=720.0,
            latitude=51.441,
            longitude=5.481,
            electricity_demand_kwh_m2_yr=65.0,
        ),
    ]

    profile_scales = [(0.8, 0.75), (0.55, 0.45)]
    for building, (demand_scale, pv_scale) in zip(
        buildings, profile_scales, strict=True
    ):
        await _replace_timeseries(
            db,
            building.id,
            ProfileKind.DEMAND,
            year,
            _scale_profile(demand_values, demand_scale),
        )
        await _replace_timeseries(
            db,
            building.id,
            ProfileKind.PV,
            year,
            _scale_profile(pv_values, pv_scale),
        )

    await _upsert_asset(
        db,
        environment_id=env.id,
        building_id=buildings[0].id,
        name="North Office PV",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=85.0,
    )
    await _upsert_asset(
        db,
        environment_id=env.id,
        building_id=buildings[0].id,
        name="North Office BESS",
        asset_type=AssetType.BATTERY,
        capacity_kw=55.0,
        storage_kwh=120.0,
        efficiency=0.95,
    )
    await _upsert_asset(
        db,
        environment_id=env.id,
        building_id=buildings[1].id,
        name="South Housing PV",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=48.0,
    )

    lec = await _upsert_lec(db, env.id, buildings)
    return env, lec


async def _replace_timeseries(
    db: AsyncSession,
    building_id: int,
    kind: ProfileKind,
    year: int,
    values: list[float],
) -> BuildingTimeSeries:
    await db.execute(
        delete(BuildingTimeSeries).where(
            BuildingTimeSeries.building_id == building_id,
            BuildingTimeSeries.kind == kind,
            BuildingTimeSeries.year == year,
        )
    )
    ts = BuildingTimeSeries(
        building_id=building_id,
        kind=kind,
        year=year,
        cadence_minutes=60,
        unit="kW",
        values=values,
        row_count=len(values),
    )
    db.add(ts)
    await db.flush()
    return ts


async def _upsert_scenarios(
    db: AsyncSession, env_id: int, building_id: int
) -> list[Scenario]:
    """Create 2 demo scenarios, each with a strategy and simulation."""
    _SCENARIOS: list[dict[str, Any]] = [
        {
            "name": "Rule-Based Dispatch",
            "strategy": ScenarioStrategy.SELF_CONSUMPTION,
            "algorithm": AlgorithmType.RULE_BASED,
            # Same keys and scale as compute_full_kpi_suite writes for a real run.
            "kpis": {
                "self_consumption_pct": 69.8,
                "self_sufficiency_pct": 17.0,
                "battery_cycles": 75.92,
                "total_cost_eur": 29800.0,
            },
        },
        {
            "name": "Yearly MILP Optimisation",
            "strategy": ScenarioStrategy.BALANCED,
            "algorithm": AlgorithmType.MILP,
            "kpis": {
                "self_consumption_pct": 77.0,
                "self_sufficiency_pct": 23.0,
                "battery_cycles": 189.8,
                "total_cost_eur": 34000.0,
            },
        },
    ]
    scenarios = []
    for cfg in _SCENARIOS:
        result = await db.execute(
            select(Scenario).where(
                Scenario.environment_id == env_id,
                Scenario.name == cfg["name"],
            )
        )
        sc = result.scalar_one_or_none()
        if sc is None:
            sc = Scenario(
                name=cfg["name"],
                strategy=cfg["strategy"],
                environment_id=env_id,
                parameters={
                    "pv_factor": _PV_FACTOR,
                    "bat_capacity_kwh": _BAT_CAPACITY_KWH,
                },
            )
            db.add(sc)
            await db.flush()
            print(f"  ✓ Created scenario  '{cfg['name']}'")
        else:
            print(f"  · Scenario exists   '{cfg['name']}'")

        # Strategy
        strat_result = await db.execute(
            select(Strategy).where(Strategy.scenario_id == sc.id)
        )
        strat = strat_result.scalar_one_or_none()
        if strat is None:
            strat = Strategy(
                name=f"{cfg['name']} — Building F",
                scenario_id=sc.id,
                scope=SimulationScope.BUILDING,
                building_id=building_id,
                algorithm=cfg["algorithm"],
                parameters={"year": _YEAR},
            )
            db.add(strat)
            await db.flush()

        # Simulation
        sim_result = await db.execute(
            select(Simulation).where(Simulation.strategy_id == strat.id)
        )
        sim = sim_result.scalar_one_or_none()
        if sim is None:
            sim = Simulation(
                strategy_id=strat.id,
                status=SimulationStatus.COMPLETED,
                algorithm_used=cfg["algorithm"],
                horizon_hours=8760,
                sim_year=_YEAR,
                pv_factor=_PV_FACTOR,
                bess_factor=1.0,
                power_contract_kw=_POWER_CONTRACT_KW,
                kpis=cfg["kpis"],
            )
            db.add(sim)
            await db.flush()
        elif sim.kpis is not None and "SC" in sim.kpis:
            # Demo DBs seeded before #434 carry the legacy SC/SS fraction keys.
            sim.kpis = cfg["kpis"]
            await db.flush()

        scenarios.append(sc)
    return scenarios


async def _ensure_comparison(
    db: AsyncSession, building_id: int, year: int
) -> AlgorithmComparison:
    result = await db.execute(
        select(AlgorithmComparison).where(
            AlgorithmComparison.building_id == building_id,
            AlgorithmComparison.year == year,
        )
    )
    comp = result.scalar_one_or_none()
    if comp is not None:
        return comp
    comp = AlgorithmComparison(
        building_id=building_id,
        year=year,
        pv_factor=_PV_FACTOR,
        bat_capacity_kwh=_BAT_CAPACITY_KWH,
        bat_power_kw=_BAT_POWER_KW,
        soc_min=_SOC_MIN,
        soc_max=_SOC_MAX,
        soc_initial=_SOC_INITIAL,
        charge_efficiency=_CHARGE_EFF,
        discharge_efficiency=_DISCHARGE_EFF,
        power_contract_kw=_POWER_CONTRACT_KW,
        status=ComparisonStatus.PENDING,
        mpc_horizon_hours=24,
        mpc_step_hours=4,
    )
    db.add(comp)
    await db.flush()
    return comp


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Demo experiments (forecasting + optimisation) with explainable AI artifacts
# and a demo schedule
# ---------------------------------------------------------------------------

_DEMO_FORECAST_EXP_NAME = "Demo: Seasonal-Naive Load Forecast (7-day)"
_DEMO_OPTIMISATION_EXP_NAME = "Demo: MetaLearn Day-Ahead Aggregator"
_DEMO_SCHEDULE_NAME = "Demo: Nightly Forecast Refresh"


def _seed_log_prefix() -> str:
    """[HH:MM:SS] prefix matching experiment_runner log formatting."""
    return datetime.now(UTC).strftime("[%H:%M:%S]")


def _forecast_run_meta(res: dict[str, Any], duration: float) -> tuple[list[str], float]:
    """Truthful execution log + duration from the real workflow payload."""
    rows = len(res.get("forecastRows") or [])
    cfg = res.get("forecastConfig") or {}
    metrics = res.get("metrics") or {}
    logs = [
        f"{_seed_log_prefix()} Loading dataset and configuring forecast "
        f"(target={cfg.get('targetRole')}, horizon=7d, quantiles p10/p50/p90)...",
        f"{_seed_log_prefix()} Executing seasonal_naive forecasting engine over "
        f"{rows} validation rows...",
        f"{_seed_log_prefix()} Forecast completed in {duration:.2f}s — "
        f"MAE {metrics.get('mae', 0):.2f} kWh, RMSE {metrics.get('rmse', 0):.2f} kWh, "
        f"sMAPE {metrics.get('smape', 0):.2f}%.",
    ]
    return logs, duration


def _optimisation_run_meta(
    res: dict[str, Any], duration: float
) -> tuple[list[str], float]:
    """Truthful execution log + duration from the real solver payload."""
    status = res.get("solverStatus") or {}
    metrics = res.get("metrics") or {}
    n_blds = len(res.get("buildingNames") or [])
    logs = [
        f"{_seed_log_prefix()} Running MetaLearn bilevel aggregator (Gurobi) "
        f"on {n_blds} building(s), 96 quarter-hour steps...",
        f"{_seed_log_prefix()} Solver finished: {status.get('status_name')} "
        f"(MIP gap {status.get('mip_gap')}) in {duration:.2f}s — "
        f"objective €{status.get('objective', 0.0):.2f}, "
        f"grid import {metrics.get('grid_import_kwh', 0.0):.2f} kWh.",
    ]
    return logs, duration


def _forecast_results_payload(dataset_id: int | None) -> dict[str, Any]:
    sys_path_added = False
    engine_pkg_dir = Path(__file__).resolve().parents[2] / "packages" / "ezcross-engine"
    if str(engine_pkg_dir) not in sys.path and engine_pkg_dir.exists():
        sys.path.insert(0, str(engine_pkg_dir))
        sys_path_added = True

    t0 = time.perf_counter()
    try:
        from ezcross_engine.forecasting.workflow import run_forecasting_workflow

        res = run_forecasting_workflow(
            csv_path=str(FORECAST_CSV),
            target_column="Realisatie [kWh]",
            covariate_columns=[
                "temperature_2m",
                "sunshine_duration",
                "shortwave_radiation",
                "relative_humidity_2m",
                "precipitation",
                "cloud_cover",
            ],
            validation_window_days=7,
            algorithm_ids=["seasonal_naive"],
            kpi_ids=["mae", "rmse", "smape"],
            quantile_levels=[0.1, 0.5, 0.9],
        )
        res["datasetId"] = dataset_id
        res["kpis"] = res.get("metrics", {})
        logs, duration = _forecast_run_meta(res, time.perf_counter() - t0)
        res["executionLogs"] = logs
        res["durationSec"] = round(duration, 2)
        return res
    finally:
        if sys_path_added:
            try:
                sys.path.remove(str(engine_pkg_dir))
            except ValueError:
                pass


def _optimisation_results_payload(
    buildings: list[str] | None = None,
    profile_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute the canonical MetaLearn aggregator engine over the
    metalearn_data_15 dataset for LEC member buildings (96 time steps) replicating
    01-day-ahead-optimization-aggregator.ipynb."""
    from app.services.metalearn_aggregator_service import run_metalearn_aggregator

    blds = buildings or list(_LEC_BUILDING_NAMES)
    pmap = profile_map or {name: f"Building_{i + 1}" for i, name in enumerate(blds)}
    t0 = time.perf_counter()
    res = run_metalearn_aggregator(
        dataset_name="metalearn_data_15",
        buildings=blds,
        profile_map=pmap,
        random_seed=42,
        simulation_start_time_step=0,
        max_episodes=1,
        episode_time_steps=96,
        seconds_per_time_step=900,
    )
    logs, duration = _optimisation_run_meta(res, time.perf_counter() - t0)
    res["executionLogs"] = logs
    res["durationSec"] = round(duration, 2)
    return res


async def _upsert_demo_experiments(
    db: AsyncSession,
    user: User,
    workspace: Workspace,
    env: Environment,
    dataset: Dataset | None,
    lec_env: Environment | None = None,
    lec: LEC | None = None,
) -> list[Experiment]:
    """Create one completed forecasting + one completed optimisation
    experiment and their explanation artifacts (computed from real result
    payloads so the Explanation Lab renders live evidence)."""
    created: list[Experiment] = []

    # --- Remove superseded synthetic demos ---------------------------------
    # The pre-restructure demo ('Demo: TiDE Load Forecast (7-day)') carried a
    # synthetic payload and must not survive alongside the real seasonal-naive
    # demo. Drop it and its explanation artifact by exact legacy name.
    _LEGACY_DEMO_NAMES = ("Demo: TiDE Load Forecast (7-day)",)
    for legacy_name in _LEGACY_DEMO_NAMES:
        legacy_res = await db.execute(
            select(Experiment).where(
                Experiment.created_by == user.id,
                Experiment.name == legacy_name,
            )
        )
        for legacy_exp in legacy_res.scalars().all():
            art_res = await db.execute(
                select(ExplanationArtifact).where(
                    ExplanationArtifact.experiment_id == legacy_exp.id
                )
            )
            for legacy_art in art_res.scalars().all():
                await db.delete(legacy_art)
            await db.delete(legacy_exp)
            await db.flush()
            print(f"  ✓ Removed superseded demo '{legacy_name}' (id={legacy_exp.id})")

    # --- Forecasting experiment -------------------------------------------
    result = await db.execute(
        select(Experiment).where(
            Experiment.created_by == user.id,
            Experiment.name == _DEMO_FORECAST_EXP_NAME,
        )
    )
    forecast_exp = result.scalar_one_or_none()
    # the forecasting dataset is not shipped in the public repo: skip this demo run without it
    forecast_payload = (
        _forecast_results_payload(dataset.id if dataset else None)
        if FORECAST_CSV.exists()
        else {}
    )
    forecast_logs = forecast_payload.pop("executionLogs", [])
    forecast_duration = forecast_payload.pop("durationSec", None)
    forecast_completed = datetime.now(UTC)
    if not forecast_payload:
        print("  ⚠ Forecast demo run skipped: forecasting dataset not found")
    elif forecast_exp is None:
        forecast_exp = Experiment(
            workspace_id=workspace.id,
            environment_id=env.id,
            created_by=user.id,
            name=_DEMO_FORECAST_EXP_NAME,
            engine_id="innova",
            service="forecasting",
            dataset_id=dataset.id if dataset else None,
            target_column="Realisatie [kWh]",
            algorithm_ids=["seasonal_naive"],
            kpi_ids=["rmse", "mae", "smape"],
            quantile_levels=[0.1, 0.5, 0.9],
            forecast_horizon_days=7,
            validation_window_days=7,
            model_selection={},
            status=ExperimentStatus.COMPLETED,
            results=forecast_payload,
            logs=forecast_logs,
            started_at=forecast_completed - timedelta(seconds=forecast_duration or 0.0),
            completed_at=forecast_completed,
            duration_sec=forecast_duration,
        )
        db.add(forecast_exp)
        await db.flush()
        print(f"  ✓ Created forecast experiment      id={forecast_exp.id}")
    else:
        forecast_exp.algorithm_ids = ["seasonal_naive"]
        forecast_exp.kpi_ids = ["rmse", "mae", "smape"]
        forecast_exp.quantile_levels = [0.1, 0.5, 0.9]
        forecast_exp.forecast_horizon_days = 7
        forecast_exp.validation_window_days = 7
        forecast_exp.model_selection = {}
        forecast_exp.results = forecast_payload
        forecast_exp.logs = forecast_logs
        forecast_exp.started_at = forecast_completed - timedelta(
            seconds=forecast_duration or 0.0
        )
        forecast_exp.completed_at = forecast_completed
        forecast_exp.duration_sec = forecast_duration
        await db.flush()
        print(f"  · Forecast experiment exists   id={forecast_exp.id}")
    if forecast_exp is not None:
        created.append(forecast_exp)

    # --- Optimisation experiment (MetaLearn day-ahead aggregator) -------
    opt_env_id = lec_env.id if lec_env else env.id
    opt_scope = "lec" if lec else "all"
    opt_lec_id = lec.id if lec else None

    if lec is not None:
        lec_buildings_res = await db.execute(
            select(Building).where(Building.lec_id == lec.id).order_by(Building.id)
        )
        lec_buildings = list(lec_buildings_res.scalars().all())
        opt_buildings = [b.name for b in lec_buildings]
        opt_profile_map = {
            b.name: f"Building_{i + 1}" for i, b in enumerate(lec_buildings)
        }
    else:
        opt_buildings = list(_LEC_BUILDING_NAMES)
        opt_profile_map = {
            name: f"Building_{i + 1}" for i, name in enumerate(opt_buildings)
        }
    opt_kpi_ids = [
        "aggregator_margin_eur",
        "grid_import_kwh",
        "grid_export_kwh",
        "pv_generation_kwh",
        "self_sufficiency_pct",
        "self_consumption_pct",
        "peak_import_kw",
        "peak_reduction_pct",
        "cost_saving",
    ]
    opt_metalearn_config = {
        "dataset_name": "metalearn_data_15",
        "buildings": opt_buildings,
        "random_seed": 42,
        "simulation_start_time_step": 0,
        "max_episodes": 1,
        "episode_time_steps": 96,
        "seconds_per_time_step": 900,
    }
    if opt_profile_map:
        opt_metalearn_config["profile_map"] = opt_profile_map

    from app.services.metalearn_aggregator_service import METALEARN_DATA_ROOT

    # the MetaLearn datasets are not shipped in the public repo: skip this demo run without them
    opt_payload = (
        _optimisation_results_payload(
            buildings=opt_buildings, profile_map=opt_profile_map
        )
        if (METALEARN_DATA_ROOT / "metalearn_data_15").exists()
        else {}
    )
    opt_logs = opt_payload.pop("executionLogs", [])
    opt_duration = opt_payload.pop("durationSec", None)
    opt_completed = datetime.now(UTC)

    opt_result = await db.execute(
        select(Experiment).where(
            Experiment.created_by == user.id,
            Experiment.name == _DEMO_OPTIMISATION_EXP_NAME,
        )
    )
    opt_exp = opt_result.scalar_one_or_none()
    if not opt_payload:
        print("  ⚠ Optimisation demo run skipped: MetaLearn dataset not found")
    elif opt_exp is None:
        opt_exp = Experiment(
            workspace_id=workspace.id,
            environment_id=opt_env_id,
            created_by=user.id,
            name=_DEMO_OPTIMISATION_EXP_NAME,
            engine_id="metalearn",
            service="optimisation",
            optimization_scope=opt_scope,
            building_ids=[],
            lec_id=opt_lec_id,
            algorithm_ids=["metalearn_gurobi_aggregator"],
            kpi_ids=opt_kpi_ids,
            metalearn_config=opt_metalearn_config,
            status=ExperimentStatus.COMPLETED,
            results=opt_payload,
            logs=opt_logs,
            started_at=opt_completed - timedelta(seconds=opt_duration or 0.0),
            completed_at=opt_completed,
            duration_sec=opt_duration,
        )
        db.add(opt_exp)
        await db.flush()
        print(f"  ✓ Created optimisation experiment  id={opt_exp.id}")
    else:
        opt_exp.environment_id = opt_env_id
        opt_exp.engine_id = "metalearn"
        opt_exp.service = "optimisation"
        opt_exp.optimization_scope = opt_scope
        opt_exp.building_ids = []
        opt_exp.lec_id = opt_lec_id
        opt_exp.results = opt_payload
        opt_exp.algorithm_ids = ["metalearn_gurobi_aggregator"]
        opt_exp.kpi_ids = opt_kpi_ids
        opt_exp.metalearn_config = opt_metalearn_config
        opt_exp.logs = opt_logs
        opt_exp.started_at = opt_completed - timedelta(seconds=opt_duration or 0.0)
        opt_exp.completed_at = opt_completed
        opt_exp.duration_sec = opt_duration
    if opt_exp is not None:
        created.append(opt_exp)

    # --- Explanation artifacts ---------------------------------------------
    # Generated via the canonical service from actual experiment results.
    from app.services.explanations.service import generate_explanation

    for exp in created:
        existing_arts = await db.execute(
            select(ExplanationArtifact).where(
                ExplanationArtifact.experiment_id == exp.id
            )
        )
        for existing in existing_arts.scalars().all():
            await db.delete(existing)
        await db.flush()
        await generate_explanation(
            db,
            experiment_id=exp.id,
            workspace_id=workspace.id,
            owner_id=user.id,
            workload=exp.service,
            target=exp.target_column or "cost",
        )
        print(f"  ✓ Explanation artifact ({exp.service})  exp={exp.id}")
    return created


def _demo_schedule_template(env_id: int, dataset_id: int | None) -> dict[str, Any]:
    """Template the schedule dispatcher feeds to create_experiment —
    mirrors the fields consumed in app/tasks/schedule_task.py."""
    return {
        "environment_id": env_id,
        "engine_id": "innova",
        "service": "forecasting",
        "dataset_id": dataset_id,
        "target_column": "Realisatie [kWh]",
        "baseline_column": None,
        "covariate_columns": [
            "temperature_2m",
            "sunshine_duration",
            "shortwave_radiation",
            "relative_humidity_2m",
            "precipitation",
            "cloud_cover",
        ],
        "algorithm_ids": ["seasonal_naive"],
        "kpi_ids": ["rmse", "mae", "smape"],
        "forecast_horizon_days": 7,
        "quantile_levels": [0.1, 0.5, 0.9],
        "model_selection": {},
    }


async def _upsert_demo_schedule(
    db: AsyncSession, user: User, env: Environment, dataset: Dataset | None
) -> ExperimentSchedule:
    """Nightly forecasting refresh schedule (02:00 UTC cron), enabled."""
    result = await db.execute(
        select(ExperimentSchedule).where(
            ExperimentSchedule.owner_id == user.id,
            ExperimentSchedule.name == _DEMO_SCHEDULE_NAME,
        )
    )
    schedule = result.scalar_one_or_none()
    template_config = _demo_schedule_template(env.id, dataset.id if dataset else None)
    cron = "0 2 * * *"
    next_run = compute_next_schedule_run(
        now=datetime.now(UTC),
        interval_seconds=None,
        cron_expression=cron,
    )
    if schedule is None:
        schedule = ExperimentSchedule(
            owner_id=user.id,
            name=_DEMO_SCHEDULE_NAME,
            template_config=template_config,
            cron_expression=cron,
            enabled=True,
            next_run_at=next_run,
        )
        db.add(schedule)
        await db.flush()
        print(f"  ✓ Created schedule  id={schedule.id}")
    else:
        schedule.template_config = template_config
        schedule.cron_expression = cron
        schedule.enabled = True
        schedule.next_run_at = next_run
        await db.flush()
        print(f"  · Schedule exists    id={schedule.id}")
    return schedule


# Entry point
# ---------------------------------------------------------------------------


async def seed() -> None:
    print("\n[seed_demo] Starting demo seed …\n")

    # Parse CSVs first (no DB touch until we know files are OK)
    missing = [p for p in (DEMAND_CSV, PV_CSV) if not p.exists()]
    if missing:
        print(
            "[seed_demo] ⚠  CSV fixture files not found — generating "
            "synthetic 8760-pt profiles:\n" + "\n".join(f"  {p}" for p in missing)
        )
        demand_values, pv_values = _synthetic_profiles(_YEAR)
        demand_year = pv_year = _YEAR
        print(
            f"  ✓ synthetic demand: {len(demand_values)} rows  "
            f"pv: {len(pv_values)} rows"
        )
    else:
        print("[seed_demo] Reading CSVs …")
        demand_year, demand_values = _read_profile_csv(DEMAND_CSV, "demand_kw")
        pv_year, pv_values = _read_profile_csv(PV_CSV, "pv_kw")
        print(f"  ✓ demand: {len(demand_values)} rows  pv: {len(pv_values)} rows")

    year = demand_year

    async with AsyncSessionLocal() as db:
        print("\n[seed_demo] Users …")
        user = await _upsert_user(db)

        print("\n[seed_demo] Workspaces …")
        workspace = await _upsert_workspace(db, user)

        print("\n[seed_demo] Datasets …")
        dataset = await _upsert_forecasting_dataset(db, user)

        print("\n[seed_demo] Forecast model artifacts …")
        model_root = _upsert_forecasting_model_artifacts()
        print(f"  ✓ model registry {model_root}")

        print("\n[seed_demo] Environments …")
        env = await _upsert_environment(db, user, workspace)

        print("\n[seed_demo] Buildings …")
        building = await _upsert_building(db, env.id)

        # Patch groupBuildingId
        updated_meta = dict(env.metadata_ or {})
        building_info = dict(updated_meta.get("building_info", {}))
        if building_info.get("groupBuildingId") != str(building.id):
            building_info["groupBuildingId"] = str(building.id)
            updated_meta["building_info"] = building_info
            env.metadata_ = updated_meta
            await db.flush()

        if demand_values:
            print("\n[seed_demo] Timeseries …")
            await _replace_timeseries(
                db, building.id, ProfileKind.DEMAND, year, demand_values
            )
            print(f"  ✓ demand  {len(demand_values)} rows")
            await _replace_timeseries(
                db, building.id, ProfileKind.PV, pv_year, pv_values
            )
            print(f"  ✓ pv      {len(pv_values)} rows")

        print("\n[seed_demo] Scenarios, strategies & simulations …")
        await _upsert_scenarios(db, env.id, building.id)

        print("\n[seed_demo] Algorithm comparison …")
        comp = await _ensure_comparison(db, building.id, year)
        print(f"  ✓ comparison id={comp.id}  status={comp.status}")

        print("\n[seed_demo] LEC template …")
        lec_env, lec = await _seed_lec_template(
            db,
            user,
            workspace,
            demand_values,
            pv_values,
            year,
        )
        print(f"  ✓ LEC environment id={lec_env.id}  LEC id={lec.id}")

        print("\n[seed_demo] Demo experiments + explanations …")
        await _upsert_demo_experiments(
            db, user, workspace, env, dataset, lec_env=lec_env, lec=lec
        )

        print("\n[seed_demo] Demo schedule …")
        await _upsert_demo_schedule(db, user, env, dataset)

        await db.commit()

    print(
        "\n[seed_demo] Done!\n"
        f"  User        : {_DEMO_EMAIL}  /  demo1234\n"
        f"  Workspace   : {workspace.id}  '{workspace.name}'\n"
        f"  Environment : {env.id}  '{env.name}'\n"
        f"  LEC Env     : {lec_env.id}  '{lec_env.name}'\n"
        f"  LEC         : {lec.id}  '{lec.name}'\n"
        f"  Building    : {building.id}  '{building.name}'\n"
        f"  Dataset     : {dataset.id if dataset else 'missing'}  "
        f"'{dataset.name if dataset else _FORECAST_DATASET_NAME}'\n"
    )


if __name__ == "__main__":
    asyncio.run(seed())
