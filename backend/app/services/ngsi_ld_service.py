"""Service layer for ETSI GS CIM 009 NGSI-LD interoperability and broker sync."""

from __future__ import annotations

import asyncio
import math
from collections import Counter
from typing import Any

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    EnvironmentStatus,
    EnvironmentType,
)
from app.models.environment import Environment
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.repositories.environment import get_environment
from app.services.calculations.ngsi_ld import (
    NGSI_TYPE_TO_ASSET_TYPE,
    SITE_ENTITY_TYPES,
    export_environment_to_ngsi_ld,
    import_ngsi_ld_to_environment,
    validate_ngsi_ld_bundle,
)
from app.services.ioe.ngsi_ld_client import (
    NgsiLdConfigError,
    NgsiLdError,
    broker_auth_token,
    fetch_temporal_timeseries,
    upsert_entities,
    validate_broker_url,
)

_DB_ASSET_TYPES: frozenset[str] = frozenset(item.value for item in AssetType)
_EXTRA_ASSET_METADATA_KEYS: tuple[str, ...] = (
    "thermal_capacity_kw",
    "electrical_capacity_kw",
    "max_charge_kw",
    "max_discharge_kw",
    "thermal_efficiency",
    "electrical_efficiency",
    "min_soc",
    "max_soc",
    "initial_soc",
    "cop",
    "supply_temperature_c",
    "return_temperature_c",
    "min_temperature_c",
    "max_temperature_c",
    "tilt_deg",
    "azimuth_deg",
    "collector_area_m2",
    "num_chargers",
    "v2g_capable",
    "hydrogen_output_kg_h",
)


def _finite_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    return None


def _count_entity_types(bundle: dict[str, Any]) -> tuple[int, dict[str, int]]:
    entities = bundle.get("entities")
    if not isinstance(entities, list):
        return 0, {}
    counts: Counter[str] = Counter()
    for entity in entities:
        if isinstance(entity, dict):
            etype = entity.get("type")
            if isinstance(etype, str) and etype.strip():
                counts[etype.strip()] += 1
    return len(entities), dict(sorted(counts.items()))


async def _require_owned_environment(
    db: AsyncSession,
    environment_id: int,
    user: User,
) -> Environment:
    environment = await get_environment(db, environment_id, user_id=user.id)
    if environment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment not found",
        )
    return environment


async def _verify_workspace_membership(
    db: AsyncSession,
    workspace_id: int | None,
    user: User,
) -> None:
    if workspace_id is None:
        return
    stmt = select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user.id,
    )
    member = (await db.execute(stmt)).scalar_one_or_none()
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of the target workspace",
        )


def _resolve_broker_url(broker_url: str | None) -> str:
    raw = broker_url or settings.NGSI_LD_BROKER_URL or settings.IOE_BASE_URL
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "No NGSI-LD Context Broker URL is configured. Provide broker_url "
                "in the request or set NGSI_LD_BROKER_URL."
            ),
        )
    try:
        return validate_broker_url(raw)
    except NgsiLdConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


async def export_environment(
    db: AsyncSession,
    *,
    user: User,
    environment_id: int,
) -> dict[str, Any]:
    """Export a user-owned Environment with its Buildings and Assets as NGSI-LD v1.8."""
    env = await _require_owned_environment(db, environment_id, user)

    bldg_rows = (
        (
            await db.execute(
                select(Building)
                .where(Building.environment_id == env.id)
                .order_by(Building.id)
            )
        )
        .scalars()
        .all()
    )
    asset_rows = (
        (
            await db.execute(
                select(Asset).where(Asset.environment_id == env.id).order_by(Asset.id)
            )
        )
        .scalars()
        .all()
    )

    env_meta = dict(env.metadata_) if isinstance(env.metadata_, dict) else None
    env_payload: dict[str, Any] = {
        "id": env.id,
        "name": env.name,
        "description": env.description,
        "environment_type": env.environment_type.value,
        "status": env.status.value,
        "country": env.country.value,
        "latitude": env.latitude,
        "longitude": env.longitude,
        "metadata": env_meta,
    }
    if env_meta is not None:
        import_lim = _finite_float_or_none(env_meta.get("grid_import_limit_kw"))
        export_lim = _finite_float_or_none(env_meta.get("grid_export_limit_kw"))
        if import_lim is not None:
            env_payload["grid_import_limit_kw"] = import_lim
        if export_lim is not None:
            env_payload["grid_export_limit_kw"] = export_lim

    env_payload["buildings"] = [
        {
            "id": b.id,
            "name": b.name,
            "building_type": b.building_type.value,
            "floor_area_m2": b.floor_area_m2,
            "num_floors": b.num_floors,
            "construction_year": b.construction_year,
            "height_m": b.height_m,
            "latitude": b.latitude,
            "longitude": b.longitude,
            "is_energy_hub": b.is_energy_hub,
            "connected_to_network": b.connected_to_network,
            "heating_demand_kwh_m2_yr": b.heating_demand_kwh_m2_yr,
            "cooling_demand_kwh_m2_yr": b.cooling_demand_kwh_m2_yr,
            "electricity_demand_kwh_m2_yr": b.electricity_demand_kwh_m2_yr,
            "metadata": b.metadata_,
        }
        for b in bldg_rows
    ]

    exported_assets: list[dict[str, Any]] = []
    for asset in asset_rows:
        asset_dict: dict[str, Any] = {
            "id": asset.id,
            "name": asset.name,
            "asset_type": asset.asset_type.value,
            "capacity_kw": asset.capacity_kw,
            "storage_kwh": asset.storage_kwh,
            "efficiency": asset.efficiency,
            "building_id": asset.building_id,
            "metadata": asset.metadata_,
        }
        if isinstance(asset.metadata_, dict):
            for extra_key in _EXTRA_ASSET_METADATA_KEYS:
                if (
                    extra_key in asset.metadata_
                    and asset.metadata_[extra_key] is not None
                ):
                    asset_dict[extra_key] = asset.metadata_[extra_key]
        exported_assets.append(asset_dict)
    env_payload["assets"] = exported_assets

    try:
        bundle = export_environment_to_ngsi_ld(env_payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Failed to serialize environment {env.id} to NGSI-LD: {exc}",
        ) from exc

    entity_count, entity_types = _count_entity_types(bundle)
    return {
        "environment_id": env.id,
        "environment_name": env.name,
        "entity_count": entity_count,
        "entity_types": entity_types,
        "bundle": bundle,
    }


def validate_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Validate an ETSI GS CIM 009 NGSI-LD v1.8 bundle and collect non-fatal warnings."""
    result = validate_ngsi_ld_bundle(bundle)
    entity_count, entity_types = _count_entity_types(bundle)
    warnings: list[dict[str, str]] = []

    entities = bundle.get("entities")
    if isinstance(entities, list):
        site_entities = [
            e
            for e in entities
            if isinstance(e, dict) and e.get("type") in SITE_ENTITY_TYPES
        ]
        if len(site_entities) == 0:
            warnings.append(
                {
                    "code": "MISSING_SITE_ENTITY",
                    "path": "entities",
                    "message": (
                        "Bundle contains no EnergyCommunity or Site entity; "
                        "importing as a DigiRES Environment requires exactly one."
                    ),
                }
            )
        elif len(site_entities) > 1:
            warnings.append(
                {
                    "code": "MULTIPLE_SITE_ENTITIES",
                    "path": "entities",
                    "message": (
                        f"Bundle contains {len(site_entities)} site entities; "
                        "importing as a single DigiRES Environment requires exactly one."
                    ),
                }
            )

        for idx, entity in enumerate(entities):
            if not isinstance(entity, dict):
                continue
            etype = entity.get("type")
            if etype in SITE_ENTITY_TYPES or etype == "Building":
                continue
            asset_type_attr = entity.get("assetType")
            canonical_type: str | None = None
            if (
                isinstance(asset_type_attr, dict)
                and asset_type_attr.get("type") == "Property"
                and isinstance(asset_type_attr.get("value"), str)
            ):
                canonical_type = asset_type_attr["value"]
            elif isinstance(etype, str) and etype in NGSI_TYPE_TO_ASSET_TYPE:
                canonical_type = NGSI_TYPE_TO_ASSET_TYPE[etype]

            if canonical_type is None:
                warnings.append(
                    {
                        "code": "UNKNOWN_ASSET_TYPE",
                        "path": f"entities[{idx}].type",
                        "message": f"Entity type {etype!r} is not mapped to a DigiRES asset type.",
                    }
                )
            elif canonical_type not in _DB_ASSET_TYPES:
                warnings.append(
                    {
                        "code": "UNPERSISTED_ASSET_TYPE",
                        "path": f"entities[{idx}]",
                        "message": (
                            f"Asset type {canonical_type!r} is valid in NGSI-LD but "
                            "not currently supported in the database AssetType enum and will be skipped on import."
                        ),
                    }
                )

    return {
        "valid": bool(result["valid"]),
        "errors": list(result["errors"]),
        "warnings": warnings,
        "entity_count": entity_count,
        "entity_types": entity_types,
    }


def _coerce_country(raw: Any, warnings: list[str]) -> Country:
    if isinstance(raw, str) and raw.strip():
        candidate = raw.strip().upper()
        try:
            return Country(candidate)
        except ValueError:
            warnings.append(
                f"Unsupported country {raw!r}; defaulted imported environment to 'NL'."
            )
            return Country.NL
    warnings.append("Missing country on NGSI-LD site entity; defaulted to 'NL'.")
    return Country.NL


def _coerce_environment_type(raw: Any) -> EnvironmentType:
    if isinstance(raw, str) and raw.strip():
        try:
            return EnvironmentType(raw.strip().upper())
        except ValueError:
            pass
    return EnvironmentType.LEC


def _coerce_environment_status(raw: Any) -> EnvironmentStatus:
    if isinstance(raw, str) and raw.strip():
        try:
            return EnvironmentStatus(raw.strip().upper())
        except ValueError:
            pass
    return EnvironmentStatus.DRAFT


def _coerce_building_type(
    raw: Any, warnings: list[str], bldg_name: str
) -> BuildingType:
    if isinstance(raw, str) and raw.strip():
        try:
            return BuildingType(raw.strip().upper())
        except ValueError:
            warnings.append(
                f"Building {bldg_name!r} had unsupported building_type {raw!r}; defaulted to 'MIXED'."
            )
            return BuildingType.MIXED
    return BuildingType.MIXED


async def import_environment(
    db: AsyncSession,
    *,
    user: User,
    bundle: dict[str, Any],
    workspace_id: int | None = None,
    name_override: str | None = None,
) -> dict[str, Any]:
    """Validate an NGSI-LD bundle and persist Environment, Buildings, and Assets in PostgreSQL."""
    await _verify_workspace_membership(db, workspace_id, user)

    try:
        parsed = import_ngsi_ld_to_environment(bundle)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    warnings: list[str] = []
    country = _coerce_country(parsed.get("country"), warnings)
    env_type = _coerce_environment_type(parsed.get("environment_type"))
    env_status = _coerce_environment_status(parsed.get("status"))
    env_name = (
        name_override
        or (
            str(parsed["name"]).strip()
            if isinstance(parsed.get("name"), str) and str(parsed["name"]).strip()
            else f"NGSI-LD Site {parsed.get('id', 'Imported')}"
        )
    )[:255]

    env_meta: dict[str, Any] = {}
    if isinstance(parsed.get("metadata"), dict):
        env_meta.update(parsed["metadata"])
    if parsed.get("grid_import_limit_kw") is not None:
        env_meta["grid_import_limit_kw"] = float(parsed["grid_import_limit_kw"])
    if parsed.get("grid_export_limit_kw") is not None:
        env_meta["grid_export_limit_kw"] = float(parsed["grid_export_limit_kw"])
    env_meta.setdefault("ngsi_ld_source_id", str(parsed.get("id", "")))

    env = Environment(
        name=env_name,
        description=parsed.get("description")
        if isinstance(parsed.get("description"), str)
        else None,
        environment_type=env_type,
        status=env_status,
        country=country,
        latitude=_finite_float_or_none(parsed.get("latitude")),
        longitude=_finite_float_or_none(parsed.get("longitude")),
        metadata_=env_meta or None,
        user_id=user.id,
        workspace_id=workspace_id,
    )
    db.add(env)
    await db.flush()

    old_bldg_to_new_id: dict[str, int] = {}
    buildings_created = 0
    for bldg_data in parsed.get("buildings", []):
        raw_bldg_name = bldg_data.get("name")
        bldg_name = (
            str(raw_bldg_name).strip()
            if isinstance(raw_bldg_name, str) and raw_bldg_name.strip()
            else f"Building {bldg_data.get('id', buildings_created + 1)}"
        )[:255]
        bldg_type = _coerce_building_type(
            bldg_data.get("building_type"), warnings, bldg_name
        )
        raw_area = _finite_float_or_none(bldg_data.get("floor_area_m2"))
        floor_area_m2 = raw_area if raw_area is not None and raw_area > 0.0 else 100.0
        if raw_area is None or raw_area <= 0.0:
            warnings.append(
                f"Building {bldg_name!r} had missing or non-positive floor_area_m2; defaulted to 100.0 m²."
            )
        raw_floors = bldg_data.get("num_floors")
        num_floors = (
            int(raw_floors)
            if isinstance(raw_floors, int)
            and not isinstance(raw_floors, bool)
            and raw_floors >= 1
            else 1
        )
        raw_year = bldg_data.get("construction_year")
        construction_year = (
            int(raw_year)
            if isinstance(raw_year, int) and not isinstance(raw_year, bool)
            else None
        )

        bldg = Building(
            name=bldg_name,
            building_type=bldg_type,
            floor_area_m2=floor_area_m2,
            num_floors=num_floors,
            construction_year=construction_year,
            height_m=_finite_float_or_none(bldg_data.get("height_m")),
            latitude=_finite_float_or_none(bldg_data.get("latitude")),
            longitude=_finite_float_or_none(bldg_data.get("longitude")),
            is_energy_hub=bool(bldg_data.get("is_energy_hub", False)),
            connected_to_network=bool(bldg_data.get("connected_to_network", False)),
            heating_demand_kwh_m2_yr=_finite_float_or_none(
                bldg_data.get("heating_demand_kwh_m2_yr")
            ),
            cooling_demand_kwh_m2_yr=_finite_float_or_none(
                bldg_data.get("cooling_demand_kwh_m2_yr")
            ),
            electricity_demand_kwh_m2_yr=_finite_float_or_none(
                bldg_data.get("electricity_demand_kwh_m2_yr")
            ),
            metadata_=bldg_data.get("metadata")
            if isinstance(bldg_data.get("metadata"), dict)
            else None,
            environment_id=env.id,
        )
        db.add(bldg)
        await db.flush()
        old_bldg_to_new_id[str(bldg_data.get("id"))] = bldg.id
        buildings_created += 1

    assets_created = 0
    for asset_data in parsed.get("assets", []):
        raw_asset_type = str(asset_data.get("asset_type", ""))
        if raw_asset_type not in _DB_ASSET_TYPES:
            warnings.append(
                f"Skipped asset {asset_data.get('id')!r}: type {raw_asset_type!r} is not supported in persisted DB schema."
            )
            continue
        raw_asset_name = asset_data.get("name")
        asset_name = (
            str(raw_asset_name).strip()
            if isinstance(raw_asset_name, str) and raw_asset_name.strip()
            else f"{raw_asset_type} {asset_data.get('id', assets_created + 1)}"
        )[:255]

        capacity_kw = (
            _finite_float_or_none(asset_data.get("capacity_kw"))
            or _finite_float_or_none(asset_data.get("electrical_capacity_kw"))
            or _finite_float_or_none(asset_data.get("thermal_capacity_kw"))
            or 0.0
        )
        asset_meta: dict[str, Any] = {}
        if isinstance(asset_data.get("metadata"), dict):
            asset_meta.update(asset_data["metadata"])
        for extra_key in _EXTRA_ASSET_METADATA_KEYS:
            if extra_key in asset_data and asset_data[extra_key] is not None:
                asset_meta[extra_key] = asset_data[extra_key]

        mapped_bldg_id: int | None = None
        if asset_data.get("building_id") is not None:
            mapped_bldg_id = old_bldg_to_new_id.get(str(asset_data["building_id"]))

        asset = Asset(
            name=asset_name,
            asset_type=AssetType(raw_asset_type),
            capacity_kw=capacity_kw,
            storage_kwh=_finite_float_or_none(asset_data.get("storage_kwh")),
            efficiency=_finite_float_or_none(asset_data.get("efficiency")),
            metadata_=asset_meta or None,
            environment_id=env.id,
            building_id=mapped_bldg_id,
        )
        db.add(asset)
        assets_created += 1

    await db.commit()
    await db.refresh(env)

    return {
        "environment_id": env.id,
        "name": env.name,
        "country": env.country.value,
        "buildings_created": buildings_created,
        "assets_created": assets_created,
        "warnings": warnings,
    }


async def sync_environment_to_broker(
    db: AsyncSession,
    *,
    user: User,
    environment_id: int,
    broker_url: str | None = None,
    tenant: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Export an owned Environment to NGSI-LD and upsert all entities to a Context Broker."""
    resolved_broker = _resolve_broker_url(broker_url)
    resolved_tenant = tenant if tenant is not None else settings.NGSI_LD_TENANT
    exported = await export_environment(db, user=user, environment_id=environment_id)
    bundle = exported["bundle"]
    context = bundle.get("@context")
    entities_with_context: list[dict[str, Any]] = [
        {**entity, "@context": context} for entity in bundle["entities"]
    ]

    try:
        upsert_result = await asyncio.to_thread(
            upsert_entities,
            resolved_broker,
            entities_with_context,
            tenant=resolved_tenant,
            auth_token=broker_auth_token(resolved_broker),
            transport=transport,
        )
    except NgsiLdConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except NgsiLdError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return {
        "environment_id": environment_id,
        "broker_url": resolved_broker,
        "tenant": resolved_tenant,
        "status_code": int(upsert_result["status_code"]),
        "upserted_count": int(upsert_result["upserted_count"]),
        "entity_ids": list(upsert_result["entity_ids"]),
        "errors": list(upsert_result["errors"]),
    }


async def query_broker_temporal(
    user: User,
    *,
    broker_url: str | None,
    entity_id: str,
    attribute: str,
    start_date: str,
    end_date: str,
    tenant: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Query temporal telemetry observations from an NGSI-LD Context Broker."""
    _ = user  # Authenticated caller enforced by dependency
    if start_date >= end_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="start_date must be strictly before end_date",
        )

    resolved_broker = _resolve_broker_url(broker_url)
    resolved_tenant = tenant if tenant is not None else settings.NGSI_LD_TENANT

    try:
        observations = await asyncio.to_thread(
            fetch_temporal_timeseries,
            resolved_broker,
            entity_id=entity_id,
            attribute=attribute,
            start_iso=start_date,
            end_iso=end_date,
            tenant=resolved_tenant,
            auth_token=broker_auth_token(resolved_broker),
            transport=transport,
        )
    except NgsiLdConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except NgsiLdError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return {
        "broker_url": resolved_broker,
        "entity_id": entity_id,
        "attribute": attribute,
        "tenant": resolved_tenant,
        "point_count": len(observations),
        "start": observations[0][0] if observations else None,
        "end": observations[-1][0] if observations else None,
        "points": [{"timestamp": ts, "value": val} for ts, val in observations],
    }
