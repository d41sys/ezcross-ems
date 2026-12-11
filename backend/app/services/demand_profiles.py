"""
Demand profile generation service.

Pure functions — NO database dependency. Takes a Building ORM instance,
returns plain dicts suitable for storing in DemandProfile rows.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

from app.models.building import Building

_MIN_CONSTRUCTION_YEAR: Final[int] = 1800
_MAX_CONSTRUCTION_YEAR: Final[int] = 2100
_DEFAULT_CONSTRUCTION_YEAR: Final[int] = 2000

_HEATING_TYPE_MODIFIERS: Final[Mapping[str, float]] = MappingProxyType(
    {
        "OFFICE": 1.2,
        "SCHOOL": 0.9,
        "HOTEL": 1.1,
        "RETAIL": 0.8,
    }
)

_DEFAULT_ELEC_KWH_M2: Final[Mapping[str, float]] = MappingProxyType(
    {
        "OFFICE": 50.0,
        "SCHOOL": 20.0,
        "HOTEL": 60.0,
        "RETAIL": 40.0,
        "WAREHOUSE": 15.0,
    }
)

# 24-hour shape (indices 0-5 = 00:00-05:59 -> near zero)
_HEATING_SHAPE: Final[tuple[float, ...]] = (
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.3,
    0.8,
    1.0,
    0.9,
    0.7,
    0.6,
    0.6,
    0.7,
    0.8,
    0.9,
    1.0,
    0.8,
    0.6,
    0.5,
    0.6,
    0.8,
    1.0,
    0.9,
)

_ELEC_SHAPE_DAYTIME: Final[tuple[float, ...]] = (
    0.1,
    0.1,
    0.1,
    0.1,
    0.1,
    0.15,
    0.3,
    0.6,
    0.9,
    1.0,
    1.0,
    0.9,
    0.7,
    0.9,
    1.0,
    1.0,
    0.9,
    0.7,
    0.4,
    0.2,
    0.15,
    0.1,
    0.1,
    0.1,
)

_ELEC_SHAPE_RESIDENTIAL: Final[tuple[float, ...]] = (
    0.2,
    0.2,
    0.15,
    0.15,
    0.2,
    0.3,
    0.5,
    0.6,
    0.5,
    0.45,
    0.4,
    0.4,
    0.5,
    0.45,
    0.4,
    0.5,
    0.7,
    0.9,
    1.0,
    0.95,
    0.85,
    0.7,
    0.5,
    0.3,
)


def _validate_positive_float(value: Any, name: str) -> float:
    """Validate a finite, non-boolean number strictly greater than zero."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite positive number")
    result = float(value)
    if not math.isfinite(result) or result <= 0.0:
        raise ValueError(f"{name} must be a finite positive number")
    return result


def _validate_non_negative_float(value: Any, name: str) -> float:
    """Validate a finite, non-boolean number >= 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number")
    result = float(value)
    if not math.isfinite(result) or result < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return result


def _validate_building_type(raw: Any) -> str:
    """Normalize and validate building_type (enum or string)."""
    if raw is None:
        raise ValueError("building.building_type must not be None")
    text = raw.value if hasattr(raw, "value") else raw
    if not isinstance(text, str):
        raise ValueError("building.building_type must be a string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("building.building_type must not contain control characters")
    cleaned = text.strip().upper()
    if not cleaned:
        raise ValueError("building.building_type must not be empty")
    return cleaned


def _validate_construction_year(raw: Any) -> int:
    """Validate optional construction year (defaulting to 2000 when None)."""
    if raw is None:
        return _DEFAULT_CONSTRUCTION_YEAR
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("building.construction_year must be an integer")
    if not (_MIN_CONSTRUCTION_YEAR <= raw <= _MAX_CONSTRUCTION_YEAR):
        raise ValueError(
            f"building.construction_year must be between {_MIN_CONSTRUCTION_YEAR} "
            f"and {_MAX_CONSTRUCTION_YEAR}"
        )
    return raw


def _scale_shape(shape: Sequence[float], peak_kw: float) -> list[float]:
    """Scale a non-negative 24h profile shape to peak_kw, guarding division by zero."""
    validated_peak = _validate_non_negative_float(peak_kw, "peak_kw")
    if not shape:
        raise ValueError("Profile shape must not be empty")
    validated_shape = [_validate_non_negative_float(v, "shape value") for v in shape]
    shape_max = max(validated_shape)
    if shape_max <= 0.0:
        raise ValueError("Profile shape max must be positive")
    return [s / shape_max * validated_peak for s in validated_shape]


def generate_demand_profiles(building: Building) -> list[dict[str, Any]]:
    """
    Generate simplified 24-hour demand profiles for a building.

    Returns a list of dicts each containing:
        demand_type (str), resolution (str), values (list[float] 24 items in kW),
        peak_kw (float), annual_kwh (float)
    """
    if building is None:
        raise ValueError("building must not be None")

    floor_area = _validate_positive_float(
        getattr(building, "floor_area_m2", None), "building.floor_area_m2"
    )
    btype = _validate_building_type(getattr(building, "building_type", None))
    year = _validate_construction_year(getattr(building, "construction_year", None))

    profiles: list[dict[str, Any]] = []

    # ---------------------------------------------------------------
    # Space heating
    # ---------------------------------------------------------------
    raw_heating = getattr(building, "heating_demand_kwh_m2_yr", None)
    if raw_heating is None:
        if year < 1975:
            heating_kwh_m2 = 180.0
        elif year < 1990:
            heating_kwh_m2 = 120.0
        elif year < 2010:
            heating_kwh_m2 = 80.0
        else:
            heating_kwh_m2 = 40.0

        heating_kwh_m2 *= _HEATING_TYPE_MODIFIERS.get(btype, 1.0)
    else:
        heating_kwh_m2 = _validate_non_negative_float(
            raw_heating, "building.heating_demand_kwh_m2_yr"
        )

    annual_kwh_heating = heating_kwh_m2 * floor_area
    peak_kw_heating = annual_kwh_heating / 2000.0
    if not math.isfinite(annual_kwh_heating) or not math.isfinite(peak_kw_heating):
        raise ValueError("Space heating demand overflowed to a non-finite value")

    heating_values = _scale_shape(_HEATING_SHAPE, peak_kw_heating)

    profiles.append(
        {
            "demand_type": "SPACE_HEATING",
            "resolution": "hourly",
            "values": heating_values,
            "peak_kw": peak_kw_heating,
            "annual_kwh": annual_kwh_heating,
        }
    )

    # ---------------------------------------------------------------
    # Electricity
    # ---------------------------------------------------------------
    raw_elec = getattr(building, "electricity_demand_kwh_m2_yr", None)
    if raw_elec is None:
        elec_kwh_m2 = _DEFAULT_ELEC_KWH_M2.get(btype, 30.0)
    else:
        elec_kwh_m2 = _validate_non_negative_float(
            raw_elec, "building.electricity_demand_kwh_m2_yr"
        )

    annual_kwh_elec = elec_kwh_m2 * floor_area
    # Diversity factor of 3: peak ~= 3x average hourly load
    peak_kw_elec = annual_kwh_elec / 8760.0 * 3.0
    if not math.isfinite(annual_kwh_elec) or not math.isfinite(peak_kw_elec):
        raise ValueError("Electricity demand overflowed to a non-finite value")

    elec_shape = (
        _ELEC_SHAPE_DAYTIME
        if btype in ("OFFICE", "SCHOOL")
        else _ELEC_SHAPE_RESIDENTIAL
    )
    elec_values = _scale_shape(elec_shape, peak_kw_elec)

    profiles.append(
        {
            "demand_type": "ELECTRICITY",
            "resolution": "hourly",
            "values": elec_values,
            "peak_kw": peak_kw_elec,
            "annual_kwh": annual_kwh_elec,
        }
    )

    return profiles
