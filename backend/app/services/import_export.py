"""CSV import and export for buildings and assets.

Exported string cells are neutralized against spreadsheet formula injection
(OWASP CWE-1236) by prefixing cells that begin with formula trigger characters
(``=``, ``+``, ``-``, ``@``, ``\\t``, ``\\r``, including after leading whitespace)
with a leading single quote (``'``). Parsers intentionally preserve values
deterministically without stripping leading single quotes so legitimate names
starting with an apostrophe are not corrupted and re-imported untrusted CSVs
cannot re-arm formula payloads.
"""

import csv
import math
from collections.abc import Mapping, Sequence
from io import StringIO

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.environment import Environment
from app.models.user import User
from app.repositories.environment import get_environment

ASSET_CSV_FIELDS: tuple[str, ...] = (
    "name",
    "asset_type",
    "capacity_kw",
    "efficiency",
)
BUILDING_CSV_FIELDS: tuple[str, ...] = (
    "name",
    "building_type",
    "floor_area_m2",
    "construction_year",
)

_FORMULA_TRIGGER_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@")
_RAW_TRIGGER_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
_LEADING_WHITESPACE_CHARS = " \t\r\n"

MAX_CSV_CHARS = 5_000_000
MIN_CONSTRUCTION_YEAR = 1600
MAX_CONSTRUCTION_YEAR = 2100


def _sanitize_csv_string(text: str) -> str:
    """Neutralize spreadsheet formula triggers in string cells (CWE-1236)."""
    if text.startswith(_RAW_TRIGGER_PREFIXES) or text.lstrip(
        _LEADING_WHITESPACE_CHARS
    ).startswith(_FORMULA_TRIGGER_PREFIXES):
        return f"'{text}"
    return text


def _sanitize_csv_cell(value: object) -> object:
    """Sanitize a single CSV cell value for safe spreadsheet export."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return ""
        return value
    text = value if isinstance(value, str) else str(value)
    return _sanitize_csv_string(text)


def export_assets_csv(assets: Sequence[Mapping[str, object]]) -> str:
    """Export assets to a CWE-1236-hardened CSV string."""
    if not assets:
        return ",".join(ASSET_CSV_FIELDS) + "\n"
    output = StringIO()
    writer = csv.DictWriter(
        output, fieldnames=list(ASSET_CSV_FIELDS), lineterminator="\n"
    )
    writer.writeheader()
    for asset in assets:
        writer.writerow(
            {
                "name": _sanitize_csv_cell(asset.get("name", "")),
                "asset_type": _sanitize_csv_cell(asset.get("asset_type", "")),
                "capacity_kw": _sanitize_csv_cell(asset.get("capacity_kw", 0)),
                "efficiency": _sanitize_csv_cell(asset.get("efficiency", "")),
            }
        )
    return output.getvalue()


def export_buildings_csv(buildings: Sequence[Mapping[str, object]]) -> str:
    """Export buildings to a CWE-1236-hardened CSV string."""
    if not buildings:
        return ",".join(BUILDING_CSV_FIELDS) + "\n"
    output = StringIO()
    writer = csv.DictWriter(
        output, fieldnames=list(BUILDING_CSV_FIELDS), lineterminator="\n"
    )
    writer.writeheader()
    for building in buildings:
        writer.writerow(
            {
                "name": _sanitize_csv_cell(building.get("name", "")),
                "building_type": _sanitize_csv_cell(building.get("building_type", "")),
                "floor_area_m2": _sanitize_csv_cell(building.get("floor_area_m2", 0)),
                "construction_year": _sanitize_csv_cell(
                    building.get("construction_year", "")
                ),
            }
        )
    return output.getvalue()


def _prepare_csv_reader(csv_content: str) -> csv.DictReader[str] | None:
    """Validate raw CSV text, strip UTF-8 BOM, and normalize header names."""
    if len(csv_content) > MAX_CSV_CHARS:
        raise ValueError(
            f"CSV payload exceeds maximum allowed length of {MAX_CSV_CHARS} characters"
        )
    if "\x00" in csv_content:
        raise ValueError("CSV content must not contain NUL bytes")

    cleaned = csv_content.lstrip("\ufeff")
    if not cleaned.strip():
        return None

    reader = csv.DictReader(StringIO(cleaned))
    if reader.fieldnames is None:
        return None
    reader.fieldnames = [
        name.strip() if isinstance(name, str) else "" for name in reader.fieldnames
    ]
    return reader


def _get_cell(row: Mapping[str | None, object], key: str) -> str:
    """Safely extract and strip a CSV cell value, handling ragged/short rows."""
    raw = row.get(key)
    if raw is None or isinstance(raw, list):
        return ""
    return str(raw).strip()


def _parse_non_negative_float(raw: str, *, field_name: str, row_num: int) -> float:
    """Parse an optional non-negative finite float (blank defaults to 0.0)."""
    if not raw:
        return 0.0
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"Row {row_num}: invalid {field_name} value {raw!r}") from exc
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(
            f"Row {row_num}: {field_name} must be a finite non-negative number, "
            f"got {raw!r}"
        )
    return value


def _parse_optional_efficiency(raw: str, *, row_num: int) -> float | None:
    """Parse an optional efficiency value in (0.0, 1.0]."""
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"Row {row_num}: invalid efficiency value {raw!r}") from exc
    if not math.isfinite(value) or value <= 0.0 or value > 1.0:
        raise ValueError(
            f"Row {row_num}: efficiency must be a finite number in (0, 1], got {raw!r}"
        )
    return value


def _parse_optional_construction_year(raw: str, *, row_num: int) -> int | None:
    """Parse an optional integer construction_year in [1600, 2100]."""
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"Row {row_num}: invalid construction_year value {raw!r}"
        ) from exc
    if value < MIN_CONSTRUCTION_YEAR or value > MAX_CONSTRUCTION_YEAR:
        raise ValueError(
            f"Row {row_num}: construction_year must be in "
            f"[{MIN_CONSTRUCTION_YEAR}, {MAX_CONSTRUCTION_YEAR}], got {raw!r}"
        )
    return value


def parse_assets_csv(csv_content: str) -> list[dict[str, object]]:
    """Parse CSV content into validated asset dicts.

    Handles UTF-8 BOM, normalized headers, and ragged/short rows. Rejects NUL
    bytes, oversized inputs, non-finite/negative ``capacity_kw``, and invalid
    ``efficiency`` outside ``(0, 1]`` with descriptive ``ValueError`` messages.
    """
    reader = _prepare_csv_reader(csv_content)
    if reader is None:
        return []

    rows: list[dict[str, object]] = []
    for row_num, row in enumerate(reader, start=2):
        name = _get_cell(row, "name")
        asset_type = _get_cell(row, "asset_type")
        if not name or not asset_type:
            continue

        capacity_kw = _parse_non_negative_float(
            _get_cell(row, "capacity_kw"),
            field_name="capacity_kw",
            row_num=row_num,
        )
        efficiency = _parse_optional_efficiency(
            _get_cell(row, "efficiency"),
            row_num=row_num,
        )
        rows.append(
            {
                "name": name,
                "asset_type": asset_type,
                "capacity_kw": capacity_kw,
                "efficiency": efficiency,
            }
        )
    return rows


def parse_buildings_csv(csv_content: str) -> list[dict[str, object]]:
    """Parse CSV content into validated building dicts.

    Handles UTF-8 BOM, normalized headers, and ragged/short rows. Rejects NUL
    bytes, oversized inputs, non-finite/negative ``floor_area_m2``, and
    ``construction_year`` values outside ``[1600, 2100]``.
    """
    reader = _prepare_csv_reader(csv_content)
    if reader is None:
        return []

    rows: list[dict[str, object]] = []
    for row_num, row in enumerate(reader, start=2):
        name = _get_cell(row, "name")
        building_type = _get_cell(row, "building_type")
        if not name or not building_type:
            continue

        floor_area_m2 = _parse_non_negative_float(
            _get_cell(row, "floor_area_m2"),
            field_name="floor_area_m2",
            row_num=row_num,
        )
        construction_year = _parse_optional_construction_year(
            _get_cell(row, "construction_year"),
            row_num=row_num,
        )
        rows.append(
            {
                "name": name,
                "building_type": building_type,
                "floor_area_m2": floor_area_m2,
                "construction_year": construction_year,
            }
        )
    return rows


async def _require_owned_environment(
    db: AsyncSession, environment_id: int, user: User
) -> Environment:
    """Verify the environment exists and belongs to the requesting user."""
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment not found",
        )
    return environment


async def export_environment_assets_csv(
    db: AsyncSession, environment_id: int, user: User
) -> str:
    """Export all assets for a user-owned environment as a sanitized CSV."""
    await _require_owned_environment(db, environment_id, user)
    result = await db.execute(
        select(Asset).where(Asset.environment_id == environment_id).order_by(Asset.id)
    )
    assets: list[dict[str, object]] = [
        {
            "name": asset.name,
            "asset_type": asset.asset_type.value.lower(),
            "capacity_kw": asset.capacity_kw,
            "efficiency": asset.efficiency,
        }
        for asset in result.scalars().all()
    ]
    return export_assets_csv(assets)


async def export_environment_buildings_csv(
    db: AsyncSession, environment_id: int, user: User
) -> str:
    """Export all buildings for a user-owned environment as a sanitized CSV."""
    await _require_owned_environment(db, environment_id, user)
    result = await db.execute(
        select(Building)
        .where(Building.environment_id == environment_id)
        .order_by(Building.id)
    )
    buildings: list[dict[str, object]] = [
        {
            "name": building.name,
            "building_type": building.building_type.value.lower(),
            "floor_area_m2": building.floor_area_m2,
            "construction_year": building.construction_year,
        }
        for building in result.scalars().all()
    ]
    return export_buildings_csv(buildings)
