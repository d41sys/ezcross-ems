"""Demo site seeder — upserts realistic demo environment configurations.

Each site config maps to an Environment + Building + Assets.  The function is
idempotent: running it multiple times will not create duplicates.
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType, Country, EnvironmentType, Role
from app.models.environment import Environment
from app.models.user import User

# ---------------------------------------------------------------------------
# Demo site specs
# ---------------------------------------------------------------------------

DEMO_SITE_CONFIGS: dict[str, dict[str, Any]] = {
    "innova": {
        "name": "Innova Innovation Campus",
        "description": (
            "Industrial campus with EV charging hub, PV carport, and battery storage"
        ),
        "environment_type": "LEC",
        "country": "NL",
        "latitude": 51.559,
        "longitude": 5.086,
        "building": {
            "name": "Innova Main Building",
            "building_type": "PRODUCTION",
            "floor_area_m2": 2500,
            "num_floors": 2,
            "construction_year": 2005,
        },
        "assets": [
            {"name": "PV Carport Array", "asset_type": "SOLAR_PV", "capacity_kw": 61.0},
            {
                "name": "BESS 100kWh",
                "asset_type": "BATTERY",
                "capacity_kw": 60.0,
                "capacity_kwh": 100.0,
            },
            {
                "name": "EV Charger Bank 1",
                "asset_type": "EV_CHARGER",
                "capacity_kw": 110.0,
            },
            {
                "name": "EV Charger Bank 2",
                "asset_type": "EV_CHARGER",
                "capacity_kw": 110.0,
            },
        ],
    },
    "befo": {
        "name": "Befo Office Park",
        "description": "Modern office with large PV rooftop and battery storage",
        "environment_type": "BUILDING",
        "country": "NL",
        "latitude": 51.442,
        "longitude": 5.479,
        "building": {
            "name": "Befo Office",
            "building_type": "OFFICE",
            "floor_area_m2": 500,
            "num_floors": 3,
            "construction_year": 2015,
        },
        "assets": [
            {
                "name": "PV Rooftop",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 168.0,
            },
            {
                "name": "BESS 100kWh",
                "asset_type": "BATTERY",
                "capacity_kw": 50.0,
                "capacity_kwh": 100.0,
            },
        ],
    },
    "households": {
        "name": "Residential Demo District",
        "description": "Three-household residential district with prosumer PV",
        "environment_type": "LEC",
        "country": "NL",
        "latitude": 51.450,
        "longitude": 5.461,
        "building": {
            "name": "Household Cluster",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 150,
            "num_floors": 2,
            "construction_year": 1985,
        },
        "assets": [
            {
                "name": "PV Household 1",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 4.5,
            },
            {
                "name": "PV Household 2",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 4.5,
            },
            {
                "name": "PV Household 3",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 4.5,
            },
        ],
    },
}

_DEMO_USER_EMAIL = "demo@digires.eu"
_DEMO_USER_NAME = "DigiRES Demo"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _require_non_empty_str(label: str, raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"Demo seeder {label} must be a non-empty string, got {raw!r}")
    return raw.strip()


def _require_finite_float(
    label: str,
    raw: Any,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"Demo seeder {label} must be a finite number, got {raw!r}")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"Demo seeder {label} must be a finite number, got {raw!r}")
    if min_value is not None:
        if strict_min and value <= min_value:
            raise ValueError(f"Demo seeder {label} must be > {min_value}, got {value}")
        if not strict_min and value < min_value:
            raise ValueError(f"Demo seeder {label} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"Demo seeder {label} must be <= {max_value}, got {value}")
    return value


def _require_int(
    label: str,
    raw: Any,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"Demo seeder {label} must be an integer, got {raw!r}")
    if min_value is not None and raw < min_value:
        raise ValueError(f"Demo seeder {label} must be >= {min_value}, got {raw}")
    if max_value is not None and raw > max_value:
        raise ValueError(f"Demo seeder {label} must be <= {max_value}, got {raw}")
    return raw


def _parse_asset_spec(
    cfg: dict[str, Any],
) -> tuple[str, AssetType, float, float | None]:
    if not isinstance(cfg, dict):
        raise ValueError(
            f"Demo seeder asset config must be a dict, got {type(cfg).__name__}"
        )
    name = _require_non_empty_str("asset.name", cfg.get("name"))
    asset_type = AssetType(
        _require_non_empty_str("asset.asset_type", cfg.get("asset_type"))
    )
    capacity_kw = _require_finite_float(
        "asset.capacity_kw", cfg.get("capacity_kw"), min_value=0.0, strict_min=True
    )
    raw_storage = cfg.get("capacity_kwh")
    storage_kwh = (
        _require_finite_float(
            "asset.capacity_kwh", raw_storage, min_value=0.0, strict_min=True
        )
        if raw_storage is not None
        else None
    )
    return name, asset_type, capacity_kw, storage_kwh


def _validate_site_config(config: dict[str, Any]) -> None:
    if not isinstance(config, dict):
        raise ValueError(
            f"Demo seeder site config must be a dict, got {type(config).__name__}"
        )
    _require_non_empty_str("environment.name", config.get("name"))
    description = config.get("description")
    if description is not None and not isinstance(description, str):
        raise ValueError(
            f"Demo seeder environment.description must be a string or None, got {description!r}"
        )
    EnvironmentType(
        _require_non_empty_str(
            "environment.environment_type", config.get("environment_type")
        )
    )
    Country(_require_non_empty_str("environment.country", config.get("country")))
    _require_finite_float(
        "environment.latitude", config.get("latitude"), min_value=-90.0, max_value=90.0
    )
    _require_finite_float(
        "environment.longitude",
        config.get("longitude"),
        min_value=-180.0,
        max_value=180.0,
    )

    building_cfg = config.get("building")
    if not isinstance(building_cfg, dict):
        raise ValueError("Demo seeder site config requires a 'building' dict")
    _require_non_empty_str("building.name", building_cfg.get("name"))
    BuildingType(
        _require_non_empty_str(
            "building.building_type", building_cfg.get("building_type")
        )
    )
    _require_finite_float(
        "building.floor_area_m2",
        building_cfg.get("floor_area_m2"),
        min_value=0.0,
        strict_min=True,
    )
    _require_int("building.num_floors", building_cfg.get("num_floors"), min_value=1)
    construction_year = building_cfg.get("construction_year")
    if construction_year is not None:
        _require_int(
            "building.construction_year",
            construction_year,
            min_value=1800,
            max_value=2200,
        )

    asset_cfgs = config.get("assets")
    if not isinstance(asset_cfgs, list):
        raise ValueError("Demo seeder site config requires an 'assets' list")
    for cfg in asset_cfgs:
        _parse_asset_spec(cfg)


async def _get_or_create_demo_user(db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.email == _DEMO_USER_EMAIL))
    user = result.scalar_one_or_none()
    if user is not None:
        return user

    user = User(
        email=_DEMO_USER_EMAIL,
        password_hash=hash_password("demo1234"),
        name=_DEMO_USER_NAME,
        role=Role.PROSUMER,
        country=Country.NL,
    )
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
        return user
    except IntegrityError:
        existing_result = await db.execute(
            select(User).where(User.email == _DEMO_USER_EMAIL)
        )
        existing = existing_result.scalar_one_or_none()
        if existing is not None:
            return existing
        raise


async def _upsert_environment(
    db: AsyncSession, user_id: int, config: dict[str, Any]
) -> Environment:
    name = _require_non_empty_str("environment.name", config.get("name"))
    environment_type = EnvironmentType(
        _require_non_empty_str(
            "environment.environment_type", config.get("environment_type")
        )
    )
    country = Country(
        _require_non_empty_str("environment.country", config.get("country"))
    )
    latitude = _require_finite_float(
        "environment.latitude", config.get("latitude"), min_value=-90.0, max_value=90.0
    )
    longitude = _require_finite_float(
        "environment.longitude",
        config.get("longitude"),
        min_value=-180.0,
        max_value=180.0,
    )
    description = config.get("description")
    if description is not None and not isinstance(description, str):
        raise ValueError(
            f"Demo seeder environment.description must be a string or None, got {description!r}"
        )

    result = await db.execute(
        select(Environment)
        .where(
            Environment.name == name,
            Environment.user_id == user_id,
        )
        .order_by(Environment.id.asc())
        .limit(1)
    )
    env = result.scalar_one_or_none()

    if env is None:
        env = Environment(
            name=name,
            description=description,
            environment_type=environment_type,
            country=country,
            latitude=latitude,
            longitude=longitude,
            user_id=user_id,
        )
        db.add(env)
        await db.flush()
    else:
        env.description = description
        env.environment_type = environment_type
        env.country = country
        env.latitude = latitude
        env.longitude = longitude

    return env


async def _upsert_building(
    db: AsyncSession, environment_id: int, building_cfg: dict[str, Any]
) -> Building:
    name = _require_non_empty_str("building.name", building_cfg.get("name"))
    building_type = BuildingType(
        _require_non_empty_str(
            "building.building_type", building_cfg.get("building_type")
        )
    )
    floor_area_m2 = _require_finite_float(
        "building.floor_area_m2",
        building_cfg.get("floor_area_m2"),
        min_value=0.0,
        strict_min=True,
    )
    num_floors = _require_int(
        "building.num_floors", building_cfg.get("num_floors"), min_value=1
    )
    raw_year = building_cfg.get("construction_year")
    construction_year = (
        _require_int(
            "building.construction_year", raw_year, min_value=1800, max_value=2200
        )
        if raw_year is not None
        else None
    )

    result = await db.execute(
        select(Building)
        .where(
            Building.environment_id == environment_id,
            Building.name == name,
        )
        .order_by(Building.id.asc())
        .limit(1)
    )
    building = result.scalar_one_or_none()
    if building is None:
        fallback_result = await db.execute(
            select(Building)
            .where(Building.environment_id == environment_id)
            .order_by(Building.id.asc())
            .limit(1)
        )
        building = fallback_result.scalar_one_or_none()

    if building is None:
        building = Building(
            environment_id=environment_id,
            name=name,
            building_type=building_type,
            floor_area_m2=floor_area_m2,
            num_floors=num_floors,
            construction_year=construction_year,
        )
        db.add(building)
        await db.flush()
    else:
        building.name = name
        building.building_type = building_type
        building.floor_area_m2 = floor_area_m2
        building.num_floors = num_floors
        building.construction_year = construction_year

    return building


async def _replace_assets(
    db: AsyncSession,
    environment_id: int,
    building_id: int,
    asset_cfgs: list[dict[str, Any]],
) -> list[Asset]:
    # Parse and validate all assets before deleting existing rows so a bad
    # config can never leave the environment with wiped assets.
    parsed_specs = [_parse_asset_spec(cfg) for cfg in asset_cfgs]

    await db.execute(delete(Asset).where(Asset.environment_id == environment_id))
    await db.flush()

    created: list[Asset] = []
    for name, asset_type, capacity_kw, storage_kwh in parsed_specs:
        asset = Asset(
            environment_id=environment_id,
            building_id=building_id,
            name=name,
            asset_type=asset_type,
            capacity_kw=capacity_kw,
            storage_kwh=storage_kwh,
        )
        db.add(asset)
        created.append(asset)

    await db.flush()
    return created


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


_HOUSEHOLD_CONFIGS: list[dict[str, Any]] = [
    {
        "name": "Demo Household 1 — Solar Prosumer",
        "description": "Single-family home with rooftop PV",
        "environment_type": "BUILDING",
        "country": "NL",
        "latitude": 51.448,
        "longitude": 5.460,
        "building": {
            "name": "Household 1",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 50.0,
            "num_floors": 2,
            "construction_year": 1990,
        },
        "assets": [
            {"name": "PV Rooftop", "asset_type": "SOLAR_PV", "capacity_kw": 4.5}
        ],
    },
    {
        "name": "Demo Household 2 — PV + Heat Pump",
        "description": "Semi-detached with rooftop PV and air-source heat pump",
        "environment_type": "BUILDING",
        "country": "NL",
        "latitude": 51.449,
        "longitude": 5.462,
        "building": {
            "name": "Household 2",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 65.0,
            "num_floors": 2,
            "construction_year": 1998,
        },
        "assets": [
            {"name": "PV Rooftop", "asset_type": "SOLAR_PV", "capacity_kw": 4.5},
            {
                "name": "Air-Source Heat Pump",
                "asset_type": "HEAT_PUMP",
                "capacity_kw": 6.0,
            },
        ],
    },
    {
        "name": "Demo Household 3 — PV + BESS",
        "description": "Detached home with rooftop PV and home battery",
        "environment_type": "BUILDING",
        "country": "NL",
        "latitude": 51.451,
        "longitude": 5.463,
        "building": {
            "name": "Household 3",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 55.0,
            "num_floors": 2,
            "construction_year": 2005,
        },
        "assets": [
            {"name": "PV Rooftop", "asset_type": "SOLAR_PV", "capacity_kw": 4.5},
            {
                "name": "Home BESS",
                "asset_type": "BATTERY",
                "capacity_kw": 3.0,
                "capacity_kwh": 5.0,
            },
        ],
    },
]


async def seed_individual_households(db: AsyncSession) -> list[dict[str, Any]]:
    """Create 3 individual BUILDING-type environments under the demo user.

    Idempotent — existing environments are updated, not duplicated.
    Returns list of {environment_id, name} for each household.
    """
    for config in _HOUSEHOLD_CONFIGS:
        _validate_site_config(config)

    created: list[dict[str, Any]] = []
    committed = False
    try:
        demo_user = await _get_or_create_demo_user(db)
        for config in _HOUSEHOLD_CONFIGS:
            env = await _upsert_environment(db, demo_user.id, config)
            building = await _upsert_building(db, env.id, config["building"])
            await _replace_assets(db, env.id, building.id, config["assets"])
            created.append({"environment_id": env.id, "name": env.name})
        await db.commit()
        committed = True
    finally:
        if not committed:
            await db.rollback()
    return created


async def update_demo_configs(db: AsyncSession) -> None:
    """Upsert all demo environments, buildings, and assets.

    Safe to call multiple times — existing rows are updated, not duplicated.
    The demo user account is preserved; only environment data is updated.
    """
    for config in DEMO_SITE_CONFIGS.values():
        _validate_site_config(config)

    committed = False
    try:
        demo_user = await _get_or_create_demo_user(db)
        for config in DEMO_SITE_CONFIGS.values():
            env = await _upsert_environment(db, demo_user.id, config)
            building = await _upsert_building(db, env.id, config["building"])
            await _replace_assets(db, env.id, building.id, config["assets"])
        await db.commit()
        committed = True
    finally:
        if not committed:
            await db.rollback()
