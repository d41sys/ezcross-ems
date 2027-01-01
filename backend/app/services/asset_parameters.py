"""One size for each asset, however it is saved.

The building panel saves an asset's figures as parameters (``assets.*``), in the
units it shows; most services read the columns of ``assets``. The two are written
together here, so that they cannot disagree.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType
from app.repositories.asset import update_asset
from app.services.config_service import ConfigService


class AssetSizeError(ValueError):
    """A saved size cannot be the size of an asset."""


class _Column(NamedTuple):
    name: str
    #: What the parameter is divided by to give the column, when it is above 1:
    #: an efficiency is shown as a percentage, or as a COP of ten times the column.
    scale: float = 1.0


_POWER = _Column("capacity_kw")
_COLUMNS: dict[AssetType, dict[str, _Column]] = {
    AssetType.BATTERY: {
        "assets.battery_rate": _POWER,
        "assets.storage_kwh": _Column("storage_kwh"),
    },
    AssetType.HEAT_PUMP: {
        "assets.capacity_kw": _POWER,
        "assets.efficiency": _Column("efficiency", 10.0),
    },
    AssetType.BOILER: {
        "assets.capacity_kw": _POWER,
        "assets.efficiency": _Column("efficiency", 100.0),
    },
}
_OTHER_COLUMNS = {"assets.capacity_kw": _POWER}

_SHARES = (
    "assets.soc_min",
    "assets.soc_max",
    "assets.initial_soc",
    "assets.end_soc",
    "assets.charge_efficiency",
    "assets.discharge_efficiency",
)


def columns_from_parameters(
    asset_type: AssetType, parameters: dict[str, Any]
) -> dict[str, float]:
    """Return the columns of an asset that *parameters* say the value of."""
    columns: dict[str, float] = {}
    for key, column in _COLUMNS.get(asset_type, _OTHER_COLUMNS).items():
        if key not in parameters:
            continue
        value = parameters[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            raise AssetSizeError(f"{key} must be a number")
        size = value / column.scale if value > 1 else float(value)
        if size < 0 or (size == 0 and column.name != "storage_kwh"):
            raise AssetSizeError(f"{key} must be more than 0")
        if column.name == "efficiency" and size > 1:
            raise AssetSizeError(f"{key} must be at most {column.scale:g}")
        columns[column.name] = size
    return columns


def shares_as_fractions(parameters: dict[str, Any]) -> dict[str, Any]:
    """Return *parameters* with states of charge and efficiencies from 0 to 1.

    The panel saves them as percentages, the API also takes fractions. An asset has
    all of them in one unit, so a single value above 1 says that they are percentages.
    So does a lowest state of charge of 1: that is 1%, a battery that must stay full
    would be of no use.
    """
    shares = {
        key: parameters[key]
        for key in _SHARES
        if isinstance(parameters.get(key), int | float)
        and not isinstance(parameters[key], bool)
    }
    if shares.get("assets.soc_min") != 1 and all(v <= 1 for v in shares.values()):
        return dict(parameters)
    return parameters | {key: value / 100.0 for key, value in shares.items()}


async def save_asset_parameters(
    db: AsyncSession, asset: Asset, parameters: dict[str, Any], *, user_id: int
) -> dict[str, Any]:
    """Save *parameters* and the columns they give; return all of the asset's."""
    for name, value in columns_from_parameters(asset.asset_type, parameters).items():
        setattr(asset, name, value)
    # Commits the columns and the parameters together.
    await ConfigService.set_many(
        db,
        scope="asset",
        scope_id=asset.id,
        parameters=parameters,
        updated_by=user_id,
    )
    return await ConfigService.get_scope_map(db, scope="asset", scope_id=asset.id)


async def save_asset(
    db: AsyncSession, asset: Asset, changes: dict[str, Any], *, user_id: int
) -> Asset:
    """Save changed columns and the parameters that already repeat them."""
    columns = _COLUMNS.get(asset.asset_type, _OTHER_COLUMNS)
    for row in await ConfigService.list_params(db, scope="asset", scope_id=asset.id):
        column = columns.get(row.key)
        if column is not None and column.name in changes:
            row.value_json = round(changes[column.name] * column.scale, 6)
            row.updated_by = user_id
    # Commits the columns and the parameters together.
    return await update_asset(db, asset, **changes)
