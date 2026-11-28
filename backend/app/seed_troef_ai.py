"""Seed and run a simple AI dispatch optimization from historical source data.

Run:
    cd backend
    DATABASE_URL=postgresql+asyncpg://digires:digires_dev@localhost:5432/digires \
      .venv/bin/python -m app.seed_troef_ai
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select, update

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.models.asset import Asset
from app.models.building import Building
from app.models.config_parameter import ConfigParameter
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    ProfileKind,
    Role,
)
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.user import User
from app.repositories.building_timeseries import upsert_building_timeseries
from app.repositories.environment_run import create_environment_run
from app.services.config_service import ConfigService
from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv
from app.services.environment_run_runner import run_environment_run

_DEMO_EMAIL = "demo@digires.eu"
_ENV_NAME = "AI Dispatch Real Data"
_LEGACY_ENV_NAME = "TROEF AI Dispatch Real Data"
_RUN_ALGORITHM = "ai_dispatch"
_ROW_ID = "ai-2021"
_ROOT = Path(__file__).resolve().parents[2]
_DATA_DIR = _ROOT / "TROEF_DT_Platform" / "data"
_DEMAND_CSV = _DATA_DIR / "ori_data" / "2_demand.csv"
_PV_CSV = _DATA_DIR / "ori_data" / "2_production.csv"
_PRICE_CSV = _DATA_DIR / "Day_ahead_price_2021.csv"
_RUNTIME_DATA_DIR = _ROOT / "uploads" / "seed" / "ai_dispatch"
_RUNTIME_DEMAND_CSV = _RUNTIME_DATA_DIR / _DEMAND_CSV.name
_RUNTIME_PV_CSV = _RUNTIME_DATA_DIR / _PV_CSV.name
_RUNTIME_PRICE_CSV = _RUNTIME_DATA_DIR / _PRICE_CSV.name
_BUILDING_NAME = "AI Building"
_BATTERY_CAPACITY_KWH = 200.0
_BATTERY_POWER_KW = 100.0
_PV_CAPACITY_KW = 11.0
_HORIZON_HOURS = 8760


async def _upsert_demo_user() -> User:
    async with AsyncSessionLocal() as db:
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
            await db.commit()
            await db.refresh(user)
        return user


def _metadata() -> dict[str, Any]:
    return {
        "source": "historical platform data",
        "year": 2021,
        "building_info": {
            "name": _BUILDING_NAME,
            "groupBuildingId": "ai-2021",
            "address": "Eindhoven, Netherlands",
            "useThermalDemand": False,
            "parameterFileName": "2_param.txt",
            "weatherAddress": "Eindhoven Airport",
            "retrofitPackage": "Basecase",
            "retrofitParameters": "5.25,3.5,1.43,0.5",
        },
        "canvas_state": {
            "hasPv": True,
            "hasBess": True,
            "hasHeatPump": False,
            "hasBoiler": False,
            "nodeStates": {},
            "nodePositions": {},
        },
        "asset_files": {
            "electricity_demand_csv": {
                "name": _RUNTIME_DEMAND_CSV.name,
                "path": str(_RUNTIME_DEMAND_CSV),
                "kind": "demand",
            },
            "pv_generation_csv": {
                "name": _RUNTIME_PV_CSV.name,
                "path": str(_RUNTIME_PV_CSV),
                "kind": "production",
            },
            "day_ahead_price_csv": {
                "name": _RUNTIME_PRICE_CSV.name,
                "path": str(_RUNTIME_PRICE_CSV),
                "kind": "price",
                "unit": "EUR/MWh",
            },
        },
        "simulation_rows": [
            {
                "id": _ROW_ID,
                "description": "AI Dispatch - 2021 real data",
                "year": "2021",
                "isThermal": "0",
                "retrofitPackage": "basecase",
                "retrofitParameters": "5.25,3.5,1.43,0.5",
                "pvFactor": "1.00",
                "batteryCapacity": "1.00",
                "batteryScale": f"{_BATTERY_CAPACITY_KWH:.2f}",
                "batteryCycle": "1",
                "batteryUse": "100.00",
                "batteryRate": f"{_BATTERY_POWER_KW:.2f}",
                "socMin": "10.00",
                "socMax": "90.00",
                "socLast": "50.00",
                "powerContract": f"{_BATTERY_POWER_KW:.2f}",
                "chargeEff": "95.00",
                "dischargeEff": "95.00",
                "status": "pending",
            }
        ],
    }


async def _upsert_building(db: Any, env: Environment) -> Building:
    result = await db.execute(
        select(Building).where(
            Building.environment_id == env.id,
            Building.name == _BUILDING_NAME,
        )
    )
    building = result.scalar_one_or_none()
    fields = {
        "name": _BUILDING_NAME,
        "building_type": BuildingType.OFFICE,
        "floor_area_m2": 1917.0,
        "num_floors": 3,
        "construction_year": 2010,
        "height_m": 10.5,
        "latitude": 51.442,
        "longitude": 5.479,
        "connected_to_network": True,
        "electricity_demand_kwh_m2_yr": 24.0,
        "heating_demand_kwh_m2_yr": 60.0,
        "cooling_demand_kwh_m2_yr": 15.0,
        "metadata_": {"source": "historical platform data/ori_data/2_param.txt"},
    }
    if building is None:
        building = Building(environment_id=env.id, **fields)
        db.add(building)
        await db.flush()
    else:
        for attr, value in fields.items():
            setattr(building, attr, value)
        await db.flush()
    return building  # type: ignore[no-any-return]


async def _upsert_asset(
    db: Any,
    *,
    env: Environment,
    building: Building,
    name: str,
    asset_type: AssetType,
    capacity_kw: float,
    storage_kwh: float | None = None,
    efficiency: float | None = None,
) -> Asset:
    asset_names = (
        (name, "TROEF PV") if name == "PV Generation" else (name, "TROEF Battery")
    )
    result = await db.execute(
        select(Asset).where(
            Asset.environment_id == env.id,
            Asset.building_id == building.id,
            Asset.name.in_(asset_names),
        )
    )
    asset = result.scalar_one_or_none()
    fields = {
        "name": name,
        "asset_type": asset_type,
        "capacity_kw": capacity_kw,
        "storage_kwh": storage_kwh,
        "efficiency": efficiency,
        "environment_id": env.id,
        "building_id": building.id,
        "metadata_": {"seed": "seed_ai"},
    }
    if asset is None:
        asset = Asset(**fields)
        db.add(asset)
        await db.flush()
    else:
        for attr, value in fields.items():
            setattr(asset, attr, value)
        await db.flush()
    return asset  # type: ignore[no-any-return]


def _normalise_profile(values: list[float]) -> list[float]:
    cleaned = [float(value) for value in values]
    if len(cleaned) >= _HORIZON_HOURS:
        return cleaned[:_HORIZON_HOURS]
    return [*cleaned, *([0.0] * (_HORIZON_HOURS - len(cleaned)))]


async def _upsert_profiles(db: Any, building: Building) -> None:
    demand = parse_demand_csv(_DEMAND_CSV.read_bytes(), expected_hours=_HORIZON_HOURS)
    pv = parse_pv_generation_csv(_PV_CSV.read_bytes(), expected_hours=_HORIZON_HOURS)

    await upsert_building_timeseries(
        db,
        building_id=building.id,
        kind=ProfileKind.DEMAND,
        year=2021,
        values=_normalise_profile(demand.values),
        unit="kW",
    )
    await upsert_building_timeseries(
        db,
        building_id=building.id,
        kind=ProfileKind.PV,
        year=2021,
        values=_normalise_profile(pv.values),
        unit="kW",
    )


async def _upsert_battery_parameters(
    db: Any,
    *,
    asset: Asset,
    user: User,
) -> None:
    await ConfigService.set_many(
        db,
        scope="asset",
        scope_id=asset.id,
        updated_by=user.id,
        parameters={
            "assets.cycle_limit_per_day": 1,
            "assets.storage_kwh": _BATTERY_CAPACITY_KWH,
            "assets.battery_use": 100.0,
            "assets.initial_soc": 50.0,
            "assets.soc_max": 90.0,
            "assets.soc_min": 10.0,
            "assets.end_soc": 50.0,
            "assets.battery_rate": _BATTERY_POWER_KW,
            "assets.ramp_rate_kw": 0.3,
            "assets.charge_efficiency": 95.0,
            "assets.discharge_efficiency": 95.0,
        },
    )


async def _clear_battery_parameters(db: Any, *, asset: Asset) -> None:
    keys = [
        "assets.cycle_limit_per_day",
        "assets.storage_kwh",
        "assets.battery_use",
        "assets.initial_soc",
        "assets.soc_max",
        "assets.soc_min",
        "assets.end_soc",
        "assets.battery_rate",
        "assets.ramp_rate_kw",
        "assets.charge_efficiency",
        "assets.discharge_efficiency",
    ]
    await db.execute(
        delete(ConfigParameter).where(
            ConfigParameter.scope == "asset",
            ConfigParameter.scope_id == asset.id,
            ConfigParameter.key.in_(keys),
        )
    )
    await db.commit()


def _prepare_runtime_data() -> None:
    _RUNTIME_DATA_DIR.mkdir(parents=True, exist_ok=True)
    for source, target in (
        (_DEMAND_CSV, _RUNTIME_DEMAND_CSV),
        (_PV_CSV, _RUNTIME_PV_CSV),
        (_PRICE_CSV, _RUNTIME_PRICE_CSV),
    ):
        shutil.copyfile(source, target)


async def seed_and_run() -> None:
    for path in (_DEMAND_CSV, _PV_CSV, _PRICE_CSV):
        if not path.exists():
            raise FileNotFoundError(path)

    user = await _upsert_demo_user()
    _prepare_runtime_data()
    metadata = _metadata()

    async with AsyncSessionLocal() as db:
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
        if env is None:
            env = Environment(
                name=_ENV_NAME,
                description="Real historical data run through ezcross-engine ai_dispatch.",
                environment_type=EnvironmentType.BUILDING,
                country=Country.NL,
                latitude=51.442,
                longitude=5.479,
                user_id=user.id,
                metadata_=metadata,
            )
            db.add(env)
            await db.commit()
            await db.refresh(env)
            print(f"Created environment {env.id}: {_ENV_NAME}")
        else:
            env.metadata_ = metadata
            await db.commit()
            await db.refresh(env)
            print(f"Updated environment {env.id}: {_ENV_NAME}")

        building = await _upsert_building(db, env)
        pv_asset = await _upsert_asset(
            db,
            env=env,
            building=building,
            name="PV Generation",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=_PV_CAPACITY_KW,
            efficiency=1.0,
        )
        battery_asset = await _upsert_asset(
            db,
            env=env,
            building=building,
            name="Battery Storage",
            asset_type=AssetType.BATTERY,
            capacity_kw=_BATTERY_POWER_KW,
            storage_kwh=_BATTERY_CAPACITY_KWH,
            efficiency=0.95,
        )
        await _clear_battery_parameters(db, asset=pv_asset)
        await _upsert_battery_parameters(db, asset=battery_asset, user=user)
        await _upsert_profiles(db, building)
        patched_metadata = dict(metadata)
        building_info = dict(patched_metadata.get("building_info", {}))
        building_info["groupBuildingId"] = str(building.id)
        patched_metadata["building_info"] = building_info
        env.metadata_ = patched_metadata
        await db.commit()
        await db.refresh(env)
        metadata = patched_metadata
        await db.execute(
            update(EnvironmentRun)
            .where(EnvironmentRun.environment_id == env.id)
            .values(input_metadata_snapshot=metadata)
        )
        await db.commit()

        run = await create_environment_run(
            db,
            environment_id=env.id,
            algorithm=_RUN_ALGORITHM,
            selected_simulation_ids=[_ROW_ID],
            input_metadata_snapshot=metadata,
        )
        await run_environment_run(run.id, db)
        await db.refresh(run)

        result_summary = run.result_summary or {}
        row = result_summary.get(_ROW_ID, {})
        print(f"Completed run {run.id} for environment {env.id}")
        print(row.get("kpis", {}))


if __name__ == "__main__":
    asyncio.run(seed_and_run())
