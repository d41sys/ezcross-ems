"""Demo site seeder — upserts realistic demo environment configurations.

Each site config maps to an Environment + Building + Assets.  The function is
idempotent: running it multiple times will not create duplicates.
"""

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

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


async def _get_or_create_demo_user(db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.email == _DEMO_USER_EMAIL))
    user = result.scalar_one_or_none()
    if user is not None:
        return user

    from passlib.context import CryptContext  # type: ignore[import-untyped]

    pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
    user = User(
        email=_DEMO_USER_EMAIL,
        password_hash=pwd_ctx.hash("demo1234"),
        name=_DEMO_USER_NAME,
        role=Role.PROSUMER,
        country=Country.NL,
    )
    db.add(user)
    await db.flush()
    return user


async def _upsert_environment(
    db: AsyncSession, user_id: int, config: dict[str, Any]
) -> Environment:
    result = await db.execute(
        select(Environment).where(
            Environment.name == config["name"],
            Environment.user_id == user_id,
        )
    )
    env = result.scalar_one_or_none()

    environment_type = EnvironmentType(config["environment_type"])
    country = Country(config["country"])

    if env is None:
        env = Environment(
            name=config["name"],
            description=config["description"],
            environment_type=environment_type,
            country=country,
            latitude=config["latitude"],
            longitude=config["longitude"],
            user_id=user_id,
        )
        db.add(env)
        await db.flush()
    else:
        env.description = config["description"]
        env.environment_type = environment_type
        env.country = country
        env.latitude = config["latitude"]
        env.longitude = config["longitude"]

    return env


async def _upsert_building(
    db: AsyncSession, environment_id: int, building_cfg: dict[str, Any]
) -> Building:
    result = await db.execute(
        select(Building).where(Building.environment_id == environment_id)
    )
    building = result.scalar_one_or_none()

    building_type = BuildingType(building_cfg["building_type"])

    if building is None:
        building = Building(
            environment_id=environment_id,
            name=building_cfg["name"],
            building_type=building_type,
            floor_area_m2=float(building_cfg["floor_area_m2"]),
            num_floors=int(building_cfg["num_floors"]),
            construction_year=building_cfg.get("construction_year"),
        )
        db.add(building)
        await db.flush()
    else:
        building.name = building_cfg["name"]
        building.building_type = building_type
        building.floor_area_m2 = float(building_cfg["floor_area_m2"])
        building.num_floors = int(building_cfg["num_floors"])
        building.construction_year = building_cfg.get("construction_year")

    return building


async def _replace_assets(
    db: AsyncSession,
    environment_id: int,
    building_id: int,
    asset_cfgs: list[dict[str, Any]],
) -> list[Asset]:
    await db.execute(delete(Asset).where(Asset.environment_id == environment_id))
    await db.flush()

    created: list[Asset] = []
    for cfg in asset_cfgs:
        asset = Asset(
            environment_id=environment_id,
            building_id=building_id,
            name=cfg["name"],
            asset_type=AssetType(cfg["asset_type"]),
            capacity_kw=float(cfg["capacity_kw"]),
            storage_kwh=float(cfg["capacity_kwh"]) if "capacity_kwh" in cfg else None,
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
    demo_user = await _get_or_create_demo_user(db)
    created = []
    for config in _HOUSEHOLD_CONFIGS:
        env = await _upsert_environment(db, demo_user.id, config)
        building = await _upsert_building(db, env.id, config["building"])
        await _replace_assets(db, env.id, building.id, config["assets"])
        created.append({"environment_id": env.id, "name": env.name})
    await db.commit()
    return created


async def update_demo_configs(db: AsyncSession) -> None:
    """Upsert all demo environments, buildings, and assets.

    Safe to call multiple times — existing rows are updated, not duplicated.
    The demo user account is preserved; only environment data is updated.
    """
    demo_user = await _get_or_create_demo_user(db)

    for _key, config in DEMO_SITE_CONFIGS.items():
        env = await _upsert_environment(db, demo_user.id, config)
        building = await _upsert_building(db, env.id, config["building"])
        await _replace_assets(db, env.id, building.id, config["assets"])

    await db.commit()
