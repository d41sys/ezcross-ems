"""Repository for energy assets scoped to environments and buildings."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment

DEFAULT_LIMIT = 50
MAX_LIMIT = 1000

_ALLOWED_ASSET_FIELDS = frozenset(
    {
        "name",
        "asset_type",
        "capacity_kw",
        "storage_kwh",
        "efficiency",
        "building_id",
        "metadata_",
    }
)


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp pagination inputs to safe non-negative bounded values."""
    safe_skip = max(0, skip)
    safe_limit = min(max(limit, 0), MAX_LIMIT)
    return safe_skip, safe_limit


def _require_finite_float(name: str, value: object) -> float:
    """Validate that a numeric field is a finite real number (excluding bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be a finite number")
    return numeric


def _normalize_asset_kwargs(
    raw_kwargs: dict[str, object],
    *,
    require_core_fields: bool,
) -> dict[str, Any]:
    """Validate allowlisted asset fields, normalizing aliases and numeric invariants."""
    if "metadata" in raw_kwargs and "metadata_" in raw_kwargs:
        raise ValueError("Cannot specify both 'metadata' and 'metadata_'")

    normalized: dict[str, Any] = {}
    for key, value in raw_kwargs.items():
        target_key = "metadata_" if key == "metadata" else key
        if target_key not in _ALLOWED_ASSET_FIELDS:
            raise ValueError(f"Unsupported asset field: {key}")

        if value is None:
            normalized[target_key] = None
            continue

        if target_key == "name":
            if not isinstance(value, str) or not value.strip():
                raise ValueError("name must be a non-empty string")
            normalized[target_key] = value.strip()
        elif target_key == "asset_type":
            if isinstance(value, AssetType):
                normalized[target_key] = value
            elif isinstance(value, str):
                normalized[target_key] = AssetType(value)
            else:
                raise ValueError("asset_type must be a valid AssetType")
        elif target_key == "capacity_kw":
            capacity = _require_finite_float("capacity_kw", value)
            if capacity <= 0.0:
                raise ValueError("capacity_kw must be positive")
            normalized[target_key] = capacity
        elif target_key == "storage_kwh":
            storage = _require_finite_float("storage_kwh", value)
            if storage < 0.0:
                raise ValueError("storage_kwh must be non-negative")
            normalized[target_key] = storage
        elif target_key == "efficiency":
            efficiency = _require_finite_float("efficiency", value)
            if not (0.0 <= efficiency <= 1.0):
                raise ValueError("efficiency must be between 0.0 and 1.0")
            normalized[target_key] = efficiency
        elif target_key == "building_id":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("building_id must be a positive integer")
            normalized[target_key] = value
        elif target_key == "metadata_":
            if not isinstance(value, dict):
                raise ValueError("metadata must be a dictionary or None")
            normalized[target_key] = value

    if require_core_fields:
        for required in ("name", "asset_type", "capacity_kw"):
            if normalized.get(required) is None:
                raise ValueError(f"{required} is required when creating an asset")

    return normalized


async def get_assets(
    db: AsyncSession,
    environment_id: int,
    skip: int = 0,
    limit: int = DEFAULT_LIMIT,
    *,
    user_id: int | None = None,
) -> list[Asset]:
    """List assets in ``environment_id`` with bounded pagination and optional owner scope."""
    if environment_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    if safe_limit == 0:
        return []

    stmt = select(Asset).where(Asset.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Asset.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    stmt = stmt.order_by(Asset.id.asc()).offset(safe_skip).limit(safe_limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_assets_by_building(
    db: AsyncSession,
    building_id: int,
    skip: int = 0,
    limit: int = DEFAULT_LIMIT,
    *,
    environment_id: int | None = None,
    user_id: int | None = None,
) -> list[Asset]:
    """List assets attached to ``building_id`` with bounded pagination and optional scoping."""
    if building_id <= 0:
        return []
    if environment_id is not None and environment_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    if safe_limit == 0:
        return []

    stmt = select(Asset).where(Asset.building_id == building_id)
    if environment_id is not None:
        stmt = stmt.where(Asset.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Asset.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    stmt = stmt.order_by(Asset.id.asc()).offset(safe_skip).limit(safe_limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_assets_by_buildings(
    db: AsyncSession,
    building_ids: Sequence[int],
    *,
    environment_id: int | None = None,
    user_id: int | None = None,
) -> list[Asset]:
    """Batch-fetch assets for multiple buildings with empty-list short-circuit."""
    valid_ids = list(dict.fromkeys(bid for bid in building_ids if bid > 0))
    if not valid_ids:
        return []
    if environment_id is not None and environment_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []

    stmt = select(Asset).where(Asset.building_id.in_(valid_ids))
    if environment_id is not None:
        stmt = stmt.where(Asset.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Asset.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    stmt = stmt.order_by(Asset.id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_unassigned_assets(
    db: AsyncSession,
    environment_id: int,
    asset_type: AssetType,
) -> list[Asset]:
    """List the assets of one type that belong to the environment but to no building."""
    result = await db.execute(
        select(Asset)
        .where(
            Asset.environment_id == environment_id,
            Asset.building_id.is_(None),
            Asset.asset_type == asset_type,
        )
        .order_by(Asset.id.asc())
    )
    return list(result.scalars().all())


async def get_assets_by_ids(
    db: AsyncSession,
    asset_ids: Sequence[int],
    *,
    environment_id: int | None = None,
    user_id: int | None = None,
) -> list[Asset]:
    """Batch-fetch assets by ID with empty-list short-circuit and optional scoping."""
    valid_ids = list(dict.fromkeys(aid for aid in asset_ids if aid > 0))
    if not valid_ids:
        return []
    if environment_id is not None and environment_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []

    stmt = select(Asset).where(Asset.id.in_(valid_ids))
    if environment_id is not None:
        stmt = stmt.where(Asset.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Asset.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    stmt = stmt.order_by(Asset.id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_assets(
    db: AsyncSession,
    environment_id: int,
    *,
    user_id: int | None = None,
) -> int:
    """Count assets in ``environment_id``, optionally scoped to ``user_id``."""
    if environment_id <= 0:
        return 0
    if user_id is not None and user_id <= 0:
        return 0

    stmt = (
        select(func.count())
        .select_from(Asset)
        .where(Asset.environment_id == environment_id)
    )
    if user_id is not None:
        stmt = stmt.join(Environment, Asset.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def get_asset(
    db: AsyncSession,
    asset_id: int,
    *,
    environment_id: int | None = None,
    user_id: int | None = None,
) -> Asset | None:
    """Fetch an asset by ID with optional environment and owner scoping."""
    if asset_id <= 0:
        return None
    if environment_id is not None and environment_id <= 0:
        return None
    if user_id is not None and user_id <= 0:
        return None

    stmt = select(Asset).where(Asset.id == asset_id)
    if environment_id is not None:
        stmt = stmt.where(Asset.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Asset.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_asset(
    db: AsyncSession, environment_id: int, **kwargs: object
) -> Asset:
    """Create a validated asset inside ``environment_id``."""
    if environment_id <= 0:
        raise ValueError("environment_id must be positive")
    validated = _normalize_asset_kwargs(kwargs, require_core_fields=True)
    asset = Asset(environment_id=environment_id, **validated)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


async def update_asset(db: AsyncSession, asset: Asset, **kwargs: object) -> Asset:
    """Apply allowlisted, validated partial updates to an asset."""
    validated = _normalize_asset_kwargs(kwargs, require_core_fields=False)
    for field_name, value in validated.items():
        if value is not None:
            setattr(asset, field_name, value)
    await db.commit()
    await db.refresh(asset)
    return asset


async def delete_asset(db: AsyncSession, asset: Asset) -> None:
    """Delete an asset row."""
    await db.delete(asset)
    await db.commit()
