"""Electricity demand profile based on occupancy patterns."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Base electricity demand (W/m²)
BASE_DEMAND: dict[str, float] = {
    "RESIDENTIAL": 10.0,
    "OFFICE": 20.0,
    "SCHOOL": 15.0,
    "RETAIL": 25.0,
    "HOTEL": 18.0,
    "WAREHOUSE": 8.0,
    "PRODUCTION": 35.0,
    "MIXED": 15.0,
}

# Hourly occupancy pattern (weekday), fraction of peak [0,1]
_WEEKDAY_SHAPE = [
    0.10,
    0.08,
    0.07,
    0.07,
    0.08,
    0.12,  # 0-5
    0.25,
    0.55,
    0.75,
    0.85,
    0.90,
    0.88,  # 6-11
    0.82,
    0.88,
    0.88,
    0.85,
    0.80,
    0.70,  # 12-17
    0.55,
    0.45,
    0.35,
    0.28,
    0.20,
    0.14,  # 18-23
]

_WEEKEND_SHAPE = [
    0.10,
    0.08,
    0.07,
    0.07,
    0.08,
    0.10,  # 0-5
    0.15,
    0.25,
    0.38,
    0.48,
    0.55,
    0.58,  # 6-11
    0.55,
    0.52,
    0.50,
    0.48,
    0.45,
    0.42,  # 12-17
    0.40,
    0.38,
    0.32,
    0.25,
    0.18,
    0.12,  # 18-23
]


def generate_electricity_profile(
    building_type: str,
    floor_area_m2: float,
    config: CalculationConfig | None = None,
) -> list[float]:
    """Generate 8,760h electricity demand profile (kWh/h).

    Uses occupancy-based daily pattern, weekday/weekend distinction.

    Args:
        building_type: BuildingType enum value as string
        floor_area_m2: Total floor area in m²

    Returns:
        List of 8,760 hourly electricity demand values in kWh.
    """
    btype = building_type.upper()
    if config:
        elec_cfg = config.get("electricity", {})
        base_demand_cfg = elec_cfg.get("base_demand_w_m2", {}) if elec_cfg else {}
        base_w_per_m2: float = float(
            base_demand_cfg.get(
                building_type,
                base_demand_cfg.get(btype, BASE_DEMAND.get(btype, 15.0)),
            )
        )
    else:
        base_w_per_m2 = BASE_DEMAND.get(btype, 15.0)

    if (
        not math.isfinite(floor_area_m2)
        or floor_area_m2 <= 0.0
        or not math.isfinite(base_w_per_m2)
        or base_w_per_m2 <= 0.0
    ):
        return [0.0] * 8760

    peak_kw = base_w_per_m2 * floor_area_m2 / 1000.0

    profile: list[float] = []
    for h in range(8760):
        day = h // 24
        hour = h % 24
        # day_of_week: 0=Monday (assuming Jan 1 is Monday for simplicity)
        dow = day % 7
        is_weekend = dow >= 5
        shape = _WEEKEND_SHAPE[hour] if is_weekend else _WEEKDAY_SHAPE[hour]
        # Slight seasonal variation: +5% winter lighting
        seasonal = 1.0 + 0.05 * math.cos(2 * math.pi * day / 365)
        demand = peak_kw * shape * seasonal
        profile.append(round(demand, 3))

    return profile
