"""Idempotent seed command for the real-data MILP fixture.

Creates or updates:
  - demo user  (demo@digires.eu)
  - "Real-Data MILP" Environment with metadata describing notebook source
  - one Building under that environment
  - building_timeseries rows for demand + PV  (8760 hourly rows each)
  - one AlgorithmComparison record  (PENDING, simulation battery params)

CSV fixture files are NOT committed to git.
Expected location:
  backend/fixtures/real_milp/demand_kw.csv
  backend/fixtures/real_milp/pv_kw.csv

CSV format (comma-delimited):
  timestamp,demand_kw           ← demand file
  2021-01-01 00:00:00,7.5
  ...  (exactly 8760 rows)

  timestamp,pv_kw               ← PV file
  2021-01-01 00:00:00,0.0
  ...  (exactly 8760 rows)

Run:
  cd backend && unset DATABASE_URL && python -m app.seed_real_milp_fixture
"""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.models.algorithm_comparison import AlgorithmComparison
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import (
    BuildingType,
    ComparisonStatus,
    Country,
    EnvironmentType,
    ProfileKind,
    Role,
)
from app.models.environment import Environment
from app.models.user import User

# ---------------------------------------------------------------------------
# Fixture file locations (monkeypatched in tests)
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "real_milp"
DEMAND_CSV = FIXTURES_DIR / "demand_kw.csv"
PV_CSV = FIXTURES_DIR / "pv_kw.csv"
EXPECTED_ROWS = 8760

# ---------------------------------------------------------------------------
# Fixture constants — building F, sim-90 "f 2021 p3 bat200"
# ---------------------------------------------------------------------------

_ENVIRONMENT_NAME = "Real-Data MILP"
_BUILDING_NAME = "Building F (Office)"
_LEGACY_ENVIRONMENT_NAME = "TROEF Real-Data MILP"
_DEMO_EMAIL = "demo@digires.eu"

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


# ---------------------------------------------------------------------------
# Pure CSV parsing (no DB, no side effects beyond reading the file)
# ---------------------------------------------------------------------------


def read_profile_csv(path: Path, value_column: str) -> tuple[int, list[float]]:
    """Parse an hourly profile CSV.

    Args:
        path: Path to the CSV file.
        value_column: Name of the numeric value column ('demand_kw' or 'pv_kw').

    Returns:
        (year, values) — year inferred from first timestamp row;
        values is a list of exactly EXPECTED_ROWS floats.

    Raises:
        FileNotFoundError: if *path* does not exist.
        ValueError: if row count != EXPECTED_ROWS or column is missing.
    """
    rows: list[float] = []
    year: int | None = None

    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fieldnames = reader.fieldnames or []
        if value_column not in fieldnames:
            raise ValueError(
                f"Column '{value_column}' not found in {path.name}. "
                f"Available columns: {fieldnames}"
            )
        for i, row in enumerate(reader):
            raw_ts = row.get("timestamp") or row.get("Timestamp") or ""
            if year is None and raw_ts:
                try:
                    year = datetime.fromisoformat(raw_ts.replace(" ", "T")).year
                except ValueError:
                    pass
            raw_val = row.get(value_column, "")
            try:
                rows.append(float(raw_val))
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"Non-numeric value at data row {i + 1} in {path.name}: {raw_val!r}"
                ) from exc

    if len(rows) != EXPECTED_ROWS:
        raise ValueError(
            f"{path.name}: expected {EXPECTED_ROWS} rows, got {len(rows)}."
        )
    return year if year is not None else _YEAR, rows


# ---------------------------------------------------------------------------
# DB helpers — idempotent upserts following demo_seeder.py conventions
# ---------------------------------------------------------------------------


async def _get_demo_user(db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.email == _DEMO_EMAIL))
    user = result.scalar_one_or_none()
    if user is not None:
        return user
    user = User(
        email=_DEMO_EMAIL,
        password_hash=hash_password("demo1234"),
        name="DigiRES Demo",
        role=Role.PROSUMER,
        country=Country.NL,
    )
    db.add(user)
    await db.flush()
    return user


async def _upsert_environment(db: AsyncSession, user_id: int) -> Environment:
    result = await db.execute(
        select(Environment).where(
            Environment.name == _ENVIRONMENT_NAME,
            Environment.user_id == user_id,
        )
    )
    env = result.scalar_one_or_none()
    if env is None:
        result = await db.execute(
            select(Environment).where(
                Environment.name == _LEGACY_ENVIRONMENT_NAME,
                Environment.user_id == user_id,
            )
        )
        env = result.scalar_one_or_none()
        if env is not None:
            env.name = _ENVIRONMENT_NAME

    meta = {
        # --- notebook provenance ---
        "source": "results_comparison.ipynb",
        "source_building_id": 3,
        "source_building_name": "F",
        "source_sim_id": 90,
        "source_sim_description": "f 2021 p3 bat200 — high PV + storage",
        "year": _YEAR,
        "pv_factor": _PV_FACTOR,
        "algorithm_cases": ["rule_based", "milp", "rolling_mpc"],
        "demand_source_column": "F Demand",
        "pv_source_column": "F production",
        "battery": {
            "capacity_kwh": _BAT_CAPACITY_KWH,
            "power_kw": _BAT_POWER_KW,
            "soc_min": _SOC_MIN,
            "soc_max": _SOC_MAX,
            "soc_initial": _SOC_INITIAL,
            "charge_efficiency": _CHARGE_EFF,
            "discharge_efficiency": _DISCHARGE_EFF,
            "power_contract_kw": _POWER_CONTRACT_KW,
        },
        # --- Frontend building info (drives the workspace UI) ---
        "building_info": {
            "name": _BUILDING_NAME,
            "groupBuildingId": "",  # filled after building is created; patched below
            "address": "Eindhoven, Netherlands",
            "useThermalDemand": False,  # electricity-only building
            "parameterFileName": "",
            "weatherAddress": "Eindhoven Airport",
            "retrofitPackage": "Basecase",
            "retrofitParameters": "5.25,3.5,1.43,0.5",
        },
        # --- Canvas state: PV + BESS enabled, heat pump / boiler off ---
        # NodeState fields are snake_case numbers matching types.ts NodeState interface.
        # Node IDs must match energy-system-flow.tsx: 'pv', 'bess', 'elecDemand'.
        "canvas_state": {
            "hasPv": True,
            "hasBess": True,
            "hasHeatPump": False,
            "hasBoiler": False,
            "nodeStates": {
                "pv": {
                    "enabled": True,
                    "capacity_kw": 100.0,  # installed PV capacity in kWp
                    "storage_kwh": 0.0,
                    "efficiency": 1.0,
                    "pv_factor": _PV_FACTOR,  # 3.0 — applied on raw profile
                    "pv_file_name": "pv_kw.csv",  # shows upload state in left panel
                },
                "bess": {
                    "enabled": True,
                    "capacity_kw": _BAT_POWER_KW,  # rated charge/discharge power
                    "storage_kwh": _BAT_CAPACITY_KWH,  # usable capacity
                    "efficiency": _CHARGE_EFF,  # 0.95
                    "soc_min": _SOC_MIN * 100,  # 20 (%)
                    "soc_max": _SOC_MAX * 100,  # 90 (%)
                    "initial_soc": _SOC_INITIAL * 100,  # 50 (%)
                    "charge_efficiency": _CHARGE_EFF * 100,  # 95
                    "discharge_efficiency": _DISCHARGE_EFF * 100,  # 95
                    "power_contract_kw": _POWER_CONTRACT_KW,
                },
                "elecDemand": {
                    "enabled": True,
                    "capacity_kw": 0.0,
                    "storage_kwh": 0.0,
                    "efficiency": 1.0,
                    "demand_profile_file_name": "demand_kw.csv",  # shows upload state
                },
            },
            "nodePositions": {},
        },
        # --- Uploaded file state (demand + PV CSVs treated as pre-loaded) ---
        "asset_files": {
            "electricity_demand_csv": {
                "name": "demand_kw.csv",
                "kind": "demand",
            },
            "pv_generation_csv": {
                "name": "pv_kw.csv",
                "kind": "production",
            },
        },
        # --- Simulation rows: one row per algorithm for comparison ---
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
                "batteryScale": "0.40",  # less optimal: rule-based dispatches less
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
                "batteryScale": "1.00",  # optimal full-year plan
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
                # rolling horizon — slightly sub-optimal vs yearly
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
        # --- Visualization defaults: compare Rule-Based (1) vs Yearly MILP (2) ---
        "visualization_run": {
            "algorithm": "Yearly MILP",
            "selectedKpis": ["SC", "SS", "BESS", "FP", "Cap", "Cost"],
            "selectedIds": ["1", "2"],
        },
    }
    description = (
        "Real measured demand + PV data from building F (2021). "
        "Used for algorithm comparison: rule-based vs yearly MILP vs rolling MPC."
    )

    if env is None:
        env = Environment(
            name=_ENVIRONMENT_NAME,
            description=description,
            environment_type=EnvironmentType.BUILDING,
            country=Country.NL,
            latitude=51.442,
            longitude=5.479,
            user_id=user_id,
            metadata_=meta,
        )
        db.add(env)
        await db.flush()
    else:
        env.description = description
        env.metadata_ = meta

    return env


async def _upsert_building(db: AsyncSession, environment_id: int) -> Building:
    result = await db.execute(
        select(Building).where(Building.environment_id == environment_id)
    )
    building = result.scalar_one_or_none()

    fields = dict(
        name=_BUILDING_NAME,
        building_type=BuildingType.OFFICE,
        floor_area_m2=1200.0,
        num_floors=3,
        construction_year=2010,
        height_m=10.5,  # 3 floors × 3.5 m
        latitude=51.442,
        longitude=5.479,
        connected_to_network=True,
        electricity_demand_kwh_m2_yr=95.0,  # from measured data
        heating_demand_kwh_m2_yr=60.0,  # typical Dutch office, kWh/m²/yr
        cooling_demand_kwh_m2_yr=15.0,
    )

    if building is None:
        building = Building(environment_id=environment_id, **fields)
        db.add(building)
        await db.flush()
    else:
        for attr, val in fields.items():
            setattr(building, attr, val)

    return building


async def _replace_timeseries(
    db: AsyncSession,
    building_id: int,
    kind: ProfileKind,
    year: int,
    values: list[float],
) -> BuildingTimeSeries:
    """Delete any existing row for (building_id, kind, year) then insert fresh."""
    await db.execute(
        delete(BuildingTimeSeries).where(
            BuildingTimeSeries.building_id == building_id,
            BuildingTimeSeries.kind == kind,
            BuildingTimeSeries.year == year,
        )
    )
    await db.flush()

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


async def _ensure_comparison(
    db: AsyncSession,
    building_id: int,
    year: int,
) -> AlgorithmComparison:
    """Return existing comparison for building+year, or create a new PENDING one."""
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
# Public entry point
# ---------------------------------------------------------------------------


async def seed() -> None:
    """Run the real-data MILP fixture seed (idempotent)."""
    # 1. Check CSV files exist before touching the DB
    missing = [p for p in (DEMAND_CSV, PV_CSV) if not p.exists()]
    if missing:
        print(
            "\n[seed_real_milp_fixture] CSV fixture files not found:\n"
            + "\n".join(f"  {p}" for p in missing)
            + "\n\nPlace the CSV files in backend/fixtures/real_milp/ and re-run."
            "\n\nExpected format:"
            "\n  demand_kw.csv  →  columns: timestamp, demand_kw   (8760 hourly rows)"
            "\n  pv_kw.csv      →  columns: timestamp, pv_kw        (8760 hourly rows)"
            "\n"
        )
        return

    # 2. Parse CSVs (pure, no DB)
    print("[seed_real_milp_fixture] Reading demand CSV ...", flush=True)
    demand_year, demand_values = read_profile_csv(DEMAND_CSV, "demand_kw")

    print("[seed_real_milp_fixture] Reading PV CSV ...", flush=True)
    pv_year, pv_values = read_profile_csv(PV_CSV, "pv_kw")

    year = demand_year  # canonical year from demand file

    # 3. Upsert all DB records in a single transaction
    async with AsyncSessionLocal() as db:
        print("[seed_real_milp_fixture] Upserting demo user ...", flush=True)
        user = await _get_demo_user(db)

        print("[seed_real_milp_fixture] Upserting environment ...", flush=True)
        env = await _upsert_environment(db, user.id)

        print("[seed_real_milp_fixture] Upserting building ...", flush=True)
        building = await _upsert_building(db, env.id)

        # Patch groupBuildingId now that we know the building PK
        updated_meta = dict(env.metadata_ or {})
        building_info = dict(updated_meta.get("building_info", {}))
        if building_info.get("groupBuildingId") != str(building.id):
            building_info["groupBuildingId"] = str(building.id)
            updated_meta["building_info"] = building_info
            env.metadata_ = updated_meta
            await db.flush()

        print(
            "[seed_real_milp_fixture] Replacing demand timeseries "
            f"({len(demand_values)} rows) ...",
            flush=True,
        )
        await _replace_timeseries(
            db, building.id, ProfileKind.DEMAND, year, demand_values
        )

        print(
            "[seed_real_milp_fixture] Replacing PV timeseries "
            f"({len(pv_values)} rows) ...",
            flush=True,
        )
        await _replace_timeseries(db, building.id, ProfileKind.PV, pv_year, pv_values)

        print("[seed_real_milp_fixture] Ensuring comparison record ...", flush=True)
        comp = await _ensure_comparison(db, building.id, year)

        await db.commit()

    print(
        "\n[seed_real_milp_fixture] Done.\n"
        f"  Environment : {env.id}  ({env.name})\n"
        f"  Building    : {building.id}  ({building.name})\n"
        f"  Demand TS   : {len(demand_values)} rows  year={demand_year}\n"
        f"  PV TS       : {len(pv_values)} rows  year={pv_year}\n"
        f"  Comparison  : {comp.id}  status={comp.status}  year={year}\n"
    )


if __name__ == "__main__":
    asyncio.run(seed())
